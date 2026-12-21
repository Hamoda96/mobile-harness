"""What an MCP tool does, from its name: reads, changes files, uses a device, or needs a yes.

The CLIs name MCP tools differently. Claude Code and Codex send `mcp__<server>__<tool>`.
Antigravity sends `mcp_<server>_<tool>` for eager tools, and `call_mcp_tool` with the
server and tool in its arguments for the rest; the hook turns that into the first form.

For the servers in our catalog the guard knows each tool (mcp/catalog.py). For any other
server it reads the words of the tool's name, and when in doubt it does not count a tool
as read-only.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ..core.device_session import inside
from ..mcp.catalog import SERVERS, Server, find

READ_WORDS = frozenset(
    {
        "analyse",
        "analyze",
        "check",
        "count",
        "coverage",
        "definition",
        "describe",
        "diagnostics",
        "discover",
        "doctor",
        "docs",
        "documentation",
        "explain",
        "fetch",
        "find",
        "get",
        "glob",
        "grep",
        "help",
        "hover",
        "info",
        "inspect",
        "issues",
        "list",
        "lookup",
        "ls",
        "outline",
        "query",
        "read",
        "references",
        "search",
        "show",
        "status",
        "symbols",
        "validate",
        "view",
    }
)
# Words that mean the tool changes something, wherever they are in the name.
CHANGE_WORDS = frozenset(
    {
        "add",
        "append",
        "apply",
        "build",
        "clean",
        "clear",
        "close",
        "commit",
        "create",
        "delete",
        "deploy",
        "disable",
        "edit",
        "enable",
        "erase",
        "exec",
        "execute",
        "generate",
        "import",
        "insert",
        "install",
        "kill",
        "launch",
        "make",
        "merge",
        "mkdir",
        "move",
        "mv",
        "new",
        "open",
        "patch",
        "post",
        "publish",
        "push",
        "remove",
        "rename",
        "replace",
        "reset",
        "rm",
        "run",
        "save",
        "scaffold",
        "send",
        "set",
        "start",
        "stop",
        "submit",
        "sync",
        "test",
        "toggle",
        "uninstall",
        "update",
        "upload",
        "write",
    }
)
# A tool whose name has one of these and a path argument writes that file.
FILE_WRITE_WORDS = frozenset(
    {
        "add",
        "append",
        "create",
        "delete",
        "edit",
        "insert",
        "make",
        "mkdir",
        "move",
        "mv",
        "new",
        "patch",
        "remove",
        "rename",
        "replace",
        "rm",
        "save",
        "update",
        "write",
    }
)
# Using a device, a simulator or a running app.
DEVICE_WORDS = frozenset(
    {
        "boot",
        "breakpoint",
        "click",
        "drag",
        "erase",
        "gesture",
        "keyboard",
        "launch",
        "lldb",
        "orientation",
        "screenshot",
        "statusbar",
        "swipe",
        "tap",
        "terminate",
        "touch",
    }
)
DEVICE_VERBS = frozenset(
    {
        "attach",
        "debug",
        "input",
        "install",
        "kill",
        "open",
        "press",
        "record",
        "reset",
        "rotate",
        "run",
        "set",
        "shake",
        "snapshot",
        "start",
        "stop",
        "toggle",
        "type",
        "uninstall",
        "wait",
    }
)
DEVICE_TARGETS = frozenset(
    {
        "app",
        "apps",
        "device",
        "devices",
        "emulator",
        "emulators",
        "flow",
        "flows",
        "screen",
        "sim",
        "sims",
        "simulator",
        "simulators",
        "ui",
    }
)
OUTSIDE_WORDS = frozenset(
    {"deploy", "distribute", "promote", "publish", "release", "rollout", "submit", "upload"}
)
# For servers outside the catalog: words that change records somewhere else (a ticket,
# a message, a server). Every ticket write needs your OK.
EXTERNAL_WORDS = OUTSIDE_WORDS | {
    "archive",
    "assign",
    "close",
    "comment",
    "create",
    "delete",
    "merge",
    "post",
    "push",
    "remove",
    "send",
    "transition",
    "update",
}
TRACKER_HINTS = ("zoho", "youtrack", "jira", "atlassian", "linear")
VERBS = READ_WORDS | CHANGE_WORDS | DEVICE_WORDS | DEVICE_VERBS


@dataclass(frozen=True)
class McpTool:
    name: str  # as the CLI sent it
    server: str  # "" when the name does not say
    tool: str
    known: Server | None  # the catalog server, when it is one of ours
    words: tuple[str, ...]
    yours: bool = False  # the server is one of your connections

    @property
    def explicit(self) -> bool:
        """The catalog lists this tool, so its lists are the whole truth for it."""
        known = self.known
        if known is None:
            return False
        lists = (known.read_tools, known.agent_tools, known.device_tools, known.ask_tools)
        return any(self.tool in group for group in lists)

    @property
    def read(self) -> bool:
        """Safe for the read-only roles: it only reads."""
        if self.known is not None:
            if self.known.read_only or self.tool in self.known.read_tools:
                return True
            if self.explicit:
                return False
        verb = next((w for w in self.words if w in VERBS), "")
        return verb in READ_WORDS and not self.device

    @property
    def device(self) -> bool:
        """It uses a device, a simulator or the running app."""
        if self.known is not None and (self.explicit or self.known.read_only):
            return self.tool in self.known.device_tools
        words = set(self.words)
        if words & DEVICE_WORDS:
            return True
        if {"build", "run"} <= words or {"run", "project"} <= words:
            return True
        return bool(words & DEVICE_VERBS and words & DEVICE_TARGETS)

    @property
    def ask_reason(self) -> str:
        """Why it needs your OK even away from a device, or ""."""
        known = self.known
        if known is not None and self.tool in known.ask_tools:
            return known.ask_tools[self.tool]
        if known is not None and known.tracker and not self.read:
            return f"It can change your team's records in {known.title}: a ticket, a comment."
        if known is not None and (self.explicit or known.read_only):
            return ""
        words = set(self.words)
        if words & OUTSIDE_WORDS:
            return "It changes something outside your machine."
        if self.yours and not self.read:
            return (
                f"It can change things in {self.server} (your connection): a ticket, a "
                "message, a record."
            )
        if words & {"install", "uninstall"} and not self.device:
            return "It installs or removes software."
        if known is None and not self.read and words & EXTERNAL_WORDS:
            return "It can change things outside this project: a ticket, a message, a server."
        return ""

    @property
    def writes_files(self) -> bool:
        """With a path argument, the path is checked like a file edit."""
        return not self.read and bool(set(self.words) & FILE_WRITE_WORDS)


# agent-device settings that destroy data, whatever the device test allows.
RISKY_SETTINGS = {
    "clear-app-state": "It deletes the app's data on the device.",
    "reset-keychain": "It wipes the simulator's keychain, for every app on it.",
}
# agent-device arguments that name a file it writes (a device test keeps them in its
# evidence folder).
FILE_ARGUMENTS = ("path", "out", "saveScript")


def risky_arguments(tool: McpTool, arguments: dict[str, Any], evidence: str | None = None) -> str:
    """Why this call asks because of its arguments, or "": a tool can be safe in general
    and destructive with one argument (agent-device `settings clear-app-state`).

    `evidence`: in a device test, the folder its files must go to."""
    known = tool.known
    if known is None or known.name != "agent-device":
        return ""
    return _agent_device_risk(known, tool.tool, arguments, evidence)


def _agent_device_risk(
    known: Server, command: str, arguments: dict[str, Any], evidence: str | None
) -> str:
    if command in known.ask_tools:
        return known.ask_tools[command]
    if command == "settings":
        setting = str(arguments.get("setting", "")).lower()
        if setting in RISKY_SETTINGS:
            return RISKY_SETTINGS[setting]
    if evidence is not None:
        for key in FILE_ARGUMENTS:
            value = arguments.get(key)
            if isinstance(value, str) and value.strip() and not inside(value, evidence):
                return f"It writes {value}, outside the device test's evidence folder."
    if command != "batch":
        return ""
    steps: Any = arguments.get("steps")
    if isinstance(steps, str):
        try:
            steps = json.loads(steps)
        except ValueError:
            return "Its steps could not be read."
    if not isinstance(steps, list):
        return "Its steps could not be read." if steps is not None else ""
    for step in steps:
        name = str(step.get("command", "")) if isinstance(step, dict) else ""
        given = step.get("input") if isinstance(step, dict) else None
        if name == "batch" or name not in known.device_tools | known.read_tools | set(
            known.ask_tools
        ):
            return f"One of its steps ({name or 'unnamed'}) is not a known device command."
        reason = _agent_device_risk(known, name, given if isinstance(given, dict) else {}, evidence)
        if reason:
            return f"One of its steps ({name}): {reason}"
    return ""


def words(name: str) -> tuple[str, ...]:
    """`DeviceInteractionInstallAndRun` -> device, interaction, install, and, run."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", name)
    return tuple(w for w in re.split(r"[^a-z0-9]+", spaced.lower()) if w)


def parse(name: str, yours: Iterable[str] = ()) -> McpTool:
    """Split an MCP tool name into its server and tool. `yours`: your connections' names."""
    own = {n.lower() for n in yours}
    server, tool = "", name
    if name.startswith("mcp__"):
        server, _, tool = name[len("mcp__") :].partition("__")
        if not tool:
            server, tool = "", server
    elif name.startswith("mcp_"):
        rest = name[len("mcp_") :]
        candidates = [alias for known in SERVERS for alias in known.names()]
        candidates += sorted(yours, key=len, reverse=True)
        for alias in candidates:
            if rest.lower().startswith(alias.lower() + "_"):
                server, tool = rest[: len(alias)], rest[len(alias) + 1 :]
                break
        else:
            tool = rest
    known = find(server) if server else None
    # A ticket tracker counts as yours by its name too: every change to a ticket asks.
    tracker = any(hint in server.lower() for hint in TRACKER_HINTS)
    mine = bool(server) and known is None and (server.lower() in own or tracker)
    return McpTool(name, server, tool, known, words(tool), mine)


def agent_tools(server: Server, write: bool, name: str = "") -> list[str]:
    """The tools a team agent may use without asking, for Claude's --allowedTools.

    `name` is the server's name in the project's config, when it differs from ours.
    """
    name = name or server.name
    if server.read_only:
        return [f"mcp__{name}"]
    tools = server.agent_tools if write else server.read_tools
    return [f"mcp__{name}__{tool}" for tool in sorted(tools)]
