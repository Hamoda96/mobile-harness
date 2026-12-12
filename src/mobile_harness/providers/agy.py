"""Google Antigravity CLI (`agy -p`).

The prompt is written to a file and the CLI is pointed at it, so long prompts and
special characters never pass through the command line.
"""

from __future__ import annotations

import json
from typing import Any

from .. import proc
from ..core.ledger import Usage
from .base import AgentCall, AgentResult, Provider

_OK_STATUSES = {"success", "succeeded", "ok", "completed", "complete", "done"}


class AgyProvider(Provider):
    name = "agy"
    vendor = "google"
    binary = "agy"

    def required_flags(self) -> dict[str, tuple[str, ...]]:
        return {"": ("--output-format", "--json-schema", "--mode", "--conversation", "--model")}

    def command(self, call: AgentCall, exe: str) -> tuple[list[str], str | None]:
        prompt_file = call.work_dir / "agy-prompt.md"
        prompt_file.write_text(call.prompt, encoding="utf-8")
        pointer = (
            f"Read the file {prompt_file} and follow its instructions exactly. "
            "It is your complete task for this turn."
        )
        argv = [exe, "-p", pointer, "--output-format", "json"]
        argv += ["--mode", "accept-edits" if call.write else "plan"]
        if call.model:
            argv += ["--model", call.model]
        if call.resume:
            argv += ["--conversation", call.resume]
        if call.schema is not None:
            argv += ["--json-schema", json.dumps(call.schema, separators=(",", ":"))]
        return argv, None

    def parse(self, call: AgentCall, result: proc.Result) -> AgentResult:
        data = self.parse_json_text(result.stdout)
        if data is None:
            return self.failure(result.stderr or result.stdout or "No output from agy.")
        session = data.get("conversation_id") or data.get("session_id") or call.resume
        usage = _usage(data.get("usage") or data.get("stats") or {})
        error = data.get("error")
        status = str(data.get("status") or "").lower()
        if error or (status and status not in _OK_STATUSES) or result.returncode != 0:
            message = error.get("message") if isinstance(error, dict) else error
            message = str(message or data.get("response") or result.stderr or status)
            return self.failure(message, usage=usage, session_id=session)
        text = str(data.get("response") or data.get("result") or "")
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
        )


def _usage(raw: Any) -> Usage:
    """Sum token counts whatever the exact field names are (they differ between versions)."""
    totals = {"input": 0, "output": 0, "cached": 0}

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                name = str(key).lower()
                if isinstance(value, int) and not isinstance(value, bool):
                    if "cache" in name:
                        totals["cached"] += value
                    elif "total" in name:
                        continue
                    elif "input" in name or "prompt" in name:
                        totals["input"] += value
                    elif "output" in name or "candidate" in name or "completion" in name:
                        totals["output"] += value
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(raw)
    return Usage(
        input_tokens=max(totals["input"] - totals["cached"], 0),
        output_tokens=totals["output"],
        cache_read_tokens=totals["cached"],
    )
