"""Pre-tool hook for Claude Code, Codex and Antigravity.

Each CLI calls `mobile-harness guard <cli>` before a tool runs and sends the tool call
as JSON on stdin. We turn it into actions (read, edit, run, MCP), ask the policy, and
answer in the CLI's own protocol:

- Claude Code: exit 0 and a `hookSpecificOutput` JSON answer, which can ask you inline.
- Codex: exit 2 with the reason on stderr. Codex cannot ask, so the guard blocks and the
  user approves once with `mobile-harness approve`.
- Antigravity: exit 0 and exactly `{"decision": ..., "reason": ...}`. agy reads the answer
  strictly (unknown fields are an error) and an error lets the tool run, so nothing else
  is printed.

When the guard cannot understand its input it blocks the call (fail-closed).
"""

from __future__ import annotations

import json
import os
import re
import shlex
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import config
from ..config.schema import DEFAULT_GLOBAL, DEFAULT_PROJECT, deep_merge
from ..core.approvals import Approvals
from ..debuglog import DebugLog
from ..paths import ProjectPaths, find_project_root
from . import mcp_rules, seen
from .globs import matches
from .policy import ALLOW, SUBAGENT_ROLES, Decision, Policy, Verdict, _strongest

CLIS = ("claude", "codex", "agy")
PATH_KEYS = (
    "file_path",
    "filePath",
    "path",
    "Path",
    "absolute_path",
    "absolutePath",
    "AbsolutePath",
    "notebook_path",
    "target_file",
    "targetFile",
    "TargetFile",
    "file",
)
COMMAND_KEYS = ("command", "cmd", "CommandLine", "commandLine", "script")
SHELL_TOOLS = re.compile(
    r"^(bash|shell|sh|exec_command|run_shell_command|run_command|local_shell|powershell|"
    r"terminal|execute_command|runterminalcommand|unified_exec)$",
    re.IGNORECASE,
)
EDIT_TOOLS = re.compile(
    r"(edit|write|replace|create|patch|notebookedit|multiedit|insert|delete_file|move|rename)",
    re.IGNORECASE,
)
READ_TOOLS = re.compile(r"(read|view|cat|open|grep|search|glob|list|ls)", re.IGNORECASE)
PATCH_FILE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$|^\*\*\* Move to: (.+)$", re.M)


@dataclass
class Action:
    kind: str  # read | edit | command | mcp
    target: str
    arguments: dict[str, Any] | None = None  # an MCP tool's arguments


def _strings(node: Any) -> Iterator[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _strings(value)


def _command_text(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, list) and value and all(isinstance(v, str) for v in value):
        shells = ("bash", "sh", "zsh", "pwsh", "powershell", "cmd")
        if (
            len(value) >= 3
            and value[0].rsplit("/", 1)[-1] in shells
            and value[1]
            in (
                "-c",
                "-lc",
                "/c",
                "-Command",
            )
        ):
            return value[2]
        return shlex.join(value)
    return None


def tool_call(event: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The tool name and its arguments, whatever the CLI's shape.

    Claude Code and Codex send `tool_name` and `tool_input`; Antigravity sends
    `toolCall: {name, args}`.
    """
    call = event.get("toolCall") or event.get("tool_call")
    source: dict[str, Any] = call if isinstance(call, dict) else event
    tool = str(source.get("tool_name") or source.get("toolName") or source.get("name") or "")
    raw_input = (
        source.get("tool_input")
        or source.get("toolInput")
        or source.get("input")
        or source.get("args")
        or source.get("arguments")
        or {}
    )
    if isinstance(raw_input, str):
        try:
            raw_input = json.loads(raw_input)
        except ValueError:
            raw_input = {"input": raw_input}
    if not isinstance(raw_input, dict):
        raw_input = {"input": raw_input}
    if tool == "call_mcp_tool":
        # Antigravity calls most MCP tools through one tool; name it like the other CLIs.
        server, name = raw_input.get("ServerName"), raw_input.get("ToolName")
        if isinstance(server, str) and isinstance(name, str) and server and name:
            arguments = raw_input.get("Arguments")
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except ValueError:
                    arguments = {"input": arguments}
            tool = f"mcp__{server}__{name}"
            raw_input = arguments if isinstance(arguments, dict) else {"input": arguments}
    return tool, raw_input


def extract_actions(event: dict[str, Any]) -> list[Action]:
    tool, tool_input = tool_call(event)
    actions: list[Action] = []

    # A call_mcp_tool left without its server and tool names is still checked as MCP.
    is_mcp = tool.startswith(("mcp__", "mcp_")) or tool == "call_mcp_tool"
    mcp_tool = mcp_rules.parse(tool) if is_mcp else None
    if mcp_tool is not None:
        actions.append(Action("mcp", tool, tool_input))

    for text in _strings(tool_input):
        if "*** Begin Patch" in text:
            for add, moved in PATCH_FILE.findall(text):
                actions.append(Action("edit", (add or moved).strip()))

    command = None
    for key in COMMAND_KEYS:
        if key in tool_input:
            command = _command_text(tool_input[key])
            break
    is_shell = bool(SHELL_TOOLS.match(tool)) or (command is not None and not tool)
    if command and (is_shell or not EDIT_TOOLS.search(tool)) and "*** Begin Patch" not in command:
        actions.append(Action("command", command))

    paths = [str(tool_input[key]) for key in PATH_KEYS if isinstance(tool_input.get(key), str)]
    for edit in tool_input.get("edits", []) if isinstance(tool_input.get("edits"), list) else []:
        if isinstance(edit, dict) and isinstance(edit.get("file_path"), str):
            paths.append(edit["file_path"])
    if paths:
        kind = "edit" if EDIT_TOOLS.search(tool) and not READ_TOOLS.fullmatch(tool) else "read"
        if tool.lower() in ("grep", "glob", "ls", "search_file_content", "list_directory"):
            kind = "read"
        if mcp_tool is not None:
            kind = "edit" if mcp_tool.writes_files else "read"
        actions.extend(Action(kind, path) for path in paths)
    return actions


def decide(policy: Policy, actions: list[Action], event: dict[str, Any]) -> Decision:
    decisions = []
    for action in actions:
        if action.kind == "read":
            decisions.append(policy.check_read(action.target))
        elif action.kind == "edit":
            decisions.append(policy.check_edit(action.target))
        elif action.kind == "command":
            decisions.append(policy.check_command(action.target))
        elif action.kind == "mcp":
            decisions.append(policy.check_mcp(action.target, action.arguments))
    # Whatever the tool, an argument that names a secret file is refused. File contents
    # being written are skipped: a .gitignore may mention local.properties.
    for text in _argument_strings(tool_call(event)[1]):
        for word in re.split(r"[\s\"'=,:;()\[\]{}<>|&]+", text):
            if not 3 <= len(word) <= 300:
                continue
            relative = policy.relative(word)
            if relative is not None and matches(relative, policy.secrets):
                reason = f"{relative} is a secret file. Agents never touch it."
                decisions.append(Decision(Verdict.DENY, reason))
                break
    return _strongest(decisions) if decisions else ALLOW


CONTENT_KEYS = frozenset(
    {"content", "new_string", "old_string", "new_source", "text", "edits", "patch", "input"}
)


def _argument_strings(node: Any, key: str = "") -> Iterator[str]:
    if key in CONTENT_KEYS:
        return
    if isinstance(node, str):
        if len(node) <= 2000:
            yield node
    elif isinstance(node, dict):
        for child_key, value in node.items():
            yield from _argument_strings(value, str(child_key))
    elif isinstance(node, list):
        for value in node:
            yield from _argument_strings(value, key)


def approval_message(request_id: str, reason: str) -> str:
    return (
        f"Blocked until the user approves (approval id {request_id}). {reason}\n"
        f"Ask the user to run this in their own terminal: mobile-harness approve {request_id}\n"
        "Then run exactly the same action again. Do not try another way around this."
    )


ASKS_INLINE = ("claude", "agy")  # CLIs that can ask the user in the Lead's own session


def asks_inline(cli: str, role: str) -> bool:
    return cli in ASKS_INLINE and role not in SUBAGENT_ROLES


def respond(cli: str, decision: Decision, message: str, role: str) -> tuple[int, str, str]:
    """Return (exit code, stdout, stderr) in the CLI's protocol."""
    if decision.verdict == Verdict.ALLOW:
        return 0, "", ""
    verdict = "ask" if decision.verdict == Verdict.ASK and asks_inline(cli, role) else "deny"
    if cli == "claude":
        payload = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": verdict,
                "permissionDecisionReason": message,
            }
        }
        return 0, json.dumps(payload), ""
    if cli == "agy":
        return 0, json.dumps({"decision": verdict, "reason": message}, ensure_ascii=False), ""
    return 2, "", message


def run_hook(cli: str, stdin_text: str, env: dict[str, str] | None = None) -> tuple[int, str, str]:
    env = dict(os.environ if env is None else env)
    role = env.get("MOBILE_HARNESS_ROLE", "lead")
    seen.mark(cli)  # proof for `doctor` that this CLI really runs the hook
    try:
        event = json.loads(stdin_text) if stdin_text.strip() else {}
        if not isinstance(event, dict):
            raise ValueError("hook input is not a JSON object")
    except ValueError as exc:
        message = f"mobile-harness guard could not read the tool call ({exc}); blocked to be safe."
        return respond(cli, Decision(Verdict.DENY, message), message, role)

    start = Path(str(event.get("cwd") or env.get("CLAUDE_PROJECT_DIR") or os.getcwd()))
    root = find_project_root(start) or start
    paths = ProjectPaths(root)
    try:
        cfg = config.effective(config.load_global(), config.load_project(paths))
    except Exception:  # a broken config must not switch the guard off
        cfg = deep_merge(DEFAULT_GLOBAL, DEFAULT_PROJECT)
    policy = Policy(root, cfg, role, env.get("MOBILE_HARNESS_TASK"))
    tool, _ = tool_call(event)
    if not tool:
        message = "mobile-harness guard could not find the tool in the call; blocked to be safe."
        return respond(cli, Decision(Verdict.DENY, message), message, role)
    decision = decide(policy, extract_actions(event), event)
    message = decision.reason
    log = DebugLog(paths.debug, enabled=bool(cfg.get("debug", {}).get("enabled", True)))

    if decision.verdict == Verdict.ASK and decision.approval_kind and decision.approval_action:
        approvals = Approvals(paths.approvals)
        if approvals.consume(decision.approval_kind, decision.approval_action):
            log.event(
                "guard", cli=cli, role=role, verdict="approved", action=decision.approval_action
            )
            return 0, "", ""
        if not asks_inline(cli, role) or env.get("MOBILE_HARNESS_UI_LEAD"):
            request = approvals.request(
                decision.approval_kind,
                decision.approval_action,
                decision.reason,
                task_id=env.get("MOBILE_HARNESS_TASK"),
                agent=f"{cli}:{role}",
            )
            message = approval_message(request.id, decision.reason)
            if env.get("MOBILE_HARNESS_UI_LEAD"):
                message = f"Waiting for approval {request.id} in the virtual office. {message}"
                decision = Decision(Verdict.DENY, message)
    if decision.verdict != Verdict.ALLOW:
        log.event(
            "guard",
            cli=cli,
            role=role,
            verdict=str(decision.verdict),
            reason=decision.reason,
            tool=tool,
        )
    return respond(cli, decision, message, role)
