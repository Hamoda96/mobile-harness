"""Claude Code (`claude -p`)."""

from __future__ import annotations

import json
from typing import Any

from .. import proc
from ..core.ledger import Usage
from .base import AgentCall, AgentResult, Provider

WRITE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")


class ClaudeProvider(Provider):
    name = "claude"
    vendor = "anthropic"
    binary = "claude"
    base_env = {
        "NO_COLOR": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_TELEMETRY": "1",
        "DISABLE_ERROR_REPORTING": "1",
    }

    def required_flags(self) -> dict[str, tuple[str, ...]]:
        return {
            "": (
                "--output-format",
                "--json-schema",
                "--permission-mode",
                "--permission-prompts",
                "--allowedTools",
                "--disallowedTools",
                "--resume",
                "--model",
            )
        }

    def command(self, call: AgentCall, exe: str) -> tuple[list[str], str | None]:
        argv = [exe, "-p", "--output-format", "json"]
        if call.model:
            argv += ["--model", call.model]
        if call.effort:
            argv += ["--effort", call.effort]
        if call.resume:
            argv += ["--resume", call.resume]
        if call.schema is not None:
            argv += ["--json-schema", json.dumps(call.schema, separators=(",", ":"))]
        if call.disable_mcp:
            argv += ["--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}']
        # Read-only roles: anything that is not explicitly allowed is refused, never asked.
        argv += ["--permission-mode", "acceptEdits" if call.write else "dontAsk"]
        argv += ["--permission-prompts", "none"]
        allowed = [f"Bash({command} *)" for command in call.allowed_commands]
        if not call.disable_mcp:
            allowed += list(call.allowed_tools)
        if allowed:
            argv.append("--allowedTools=" + ",".join(allowed))
        if not call.write:
            argv.append("--disallowedTools=" + ",".join(WRITE_TOOLS))
        argv += ["--name", f"mobile-harness {call.role}"]
        return argv, call.prompt

    def parse(self, call: AgentCall, result: proc.Result) -> AgentResult:
        try:
            data: dict[str, Any] = json.loads(result.stdout)
        except ValueError:
            return self.failure(result.stderr or result.stdout or "No output from claude.")
        usage = _usage(data.get("usage") or {}, data.get("total_cost_usd"))
        session = data.get("session_id")
        denials = data.get("permission_denials") or []
        if data.get("is_error") or str(data.get("subtype", "")).startswith("error"):
            message = str(data.get("result") or data.get("subtype") or result.stderr)
            if data.get("terminal_reason"):
                message += f" ({data['terminal_reason']})"
            return self.failure(message, usage=usage, session_id=session, denials=denials)
        text = str(data.get("result") or "")
        structured = data.get("structured_output")
        if call.schema is not None and not isinstance(structured, dict):
            structured = self.parse_json_text(text)
        return AgentResult(
            self.name,
            ok=True,
            text=text,
            data=structured if isinstance(structured, dict) else None,
            session_id=session,
            usage=usage,
            denials=denials,
        )


def _usage(raw: dict[str, Any], cost: Any) -> Usage:
    return Usage(
        input_tokens=int(raw.get("input_tokens") or 0),
        output_tokens=int(raw.get("output_tokens") or 0),
        cache_read_tokens=int(raw.get("cache_read_input_tokens") or 0),
        cache_write_tokens=int(raw.get("cache_creation_input_tokens") or 0),
        cost_usd=float(cost) if isinstance(cost, int | float) else None,
    )
