"""OpenAI Codex CLI (`codex exec --json`)."""

from __future__ import annotations

import json
from typing import Any

from .. import proc
from ..core.ledger import Usage
from .base import AgentCall, AgentResult, Provider


class CodexProvider(Provider):
    name = "codex"
    vendor = "openai"
    binary = "codex"

    def required_flags(self) -> dict[str, tuple[str, ...]]:
        return {
            "exec": ("--json", "--output-schema", "--sandbox", "--output-last-message", "--model"),
            "exec resume": ("--json", "--output-schema", "--output-last-message"),
        }

    def command(self, call: AgentCall, exe: str) -> tuple[list[str], str | None]:
        sandbox = "workspace-write" if call.write else "read-only"
        last = call.work_dir / "codex-last-message.txt"
        last.unlink(missing_ok=True)
        options = ["--json", "--output-last-message", str(last)]
        if call.model:
            options += ["--model", call.model]
        if call.effort:
            options += ["-c", f'model_reasoning_effort="{call.effort}"']
        if call.disable_mcp:
            options += ["-c", "mcp_servers={}"]
        if call.schema is not None:
            schema_path = call.work_dir / "codex-schema.json"
            schema_path.write_text(json.dumps(call.schema), encoding="utf-8")
            options += ["--output-schema", str(schema_path)]
        if call.resume:
            # `exec resume` has no --sandbox flag; the config override does the same job.
            argv = [exe, "exec", "resume", *options, "-c", f'sandbox_mode="{sandbox}"']
            return [*argv, call.resume, "-"], call.prompt
        return [exe, "exec", *options, "--sandbox", sandbox, "-"], call.prompt

    def parse(self, call: AgentCall, result: proc.Result) -> AgentResult:
        session: str | None = call.resume
        usage = Usage()
        texts: list[str] = []
        errors: list[str] = []
        for line in result.stdout.splitlines():
            try:
                event: dict[str, Any] = json.loads(line)
            except ValueError:
                continue
            kind = event.get("type", "")
            if kind == "thread.started":
                session = event.get("thread_id") or session
            elif kind == "turn.completed":
                usage = usage + _usage(event.get("usage") or {})
            elif kind == "turn.failed":
                errors.append(str((event.get("error") or {}).get("message", "turn failed")))
            elif kind == "error":
                errors.append(str(event.get("message", "error")))
            elif kind == "item.completed":
                item = event.get("item") or {}
                if item.get("type") == "agent_message" and item.get("text"):
                    texts.append(str(item["text"]))
        last_file = call.work_dir / "codex-last-message.txt"
        text = (
            last_file.read_text(encoding="utf-8", errors="replace").strip()
            if last_file.exists()
            else (texts[-1] if texts else "")
        )
        if errors or (result.returncode != 0 and not text):
            message = "\n".join(errors) or result.stderr or "codex exited with an error."
            return self.failure(message, usage=usage, session_id=session)
        data = self.parse_json_text(text) if call.schema is not None else None
        return AgentResult(
            self.name, ok=True, text=text, data=data, session_id=session, usage=usage
        )


def _usage(raw: dict[str, Any]) -> Usage:
    total_in = int(raw.get("input_tokens") or 0)
    cached = int(raw.get("cached_input_tokens") or 0)
    return Usage(
        input_tokens=max(total_in - cached, 0),
        output_tokens=int(raw.get("output_tokens") or 0),
        cache_read_tokens=cached,
    )
