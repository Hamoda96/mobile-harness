"""Google Antigravity CLI (`agy -p`).

The prompt is written to a file and the CLI is pointed at it, so long prompts and
special characters never pass through the command line.

Before each run, `agy usage --json` (agy 1.5.22 and later) tells whether the model's
quota is used up, so the role moves to the next provider without a failed turn. The
quota is per model group (for example Gemini Pro), with a five-hour and a weekly window.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .. import proc
from ..core.ledger import Usage
from .base import AgentCall, AgentResult, Provider
from .errors import ErrorKind

USAGE_TIMEOUT_S = 20
_REMAINING_KEYS = (
    "remaining_fraction",
    "remainingFraction",
    "remaining_percent",
    "remainingPercent",
    "percent_remaining",
)
_RESET_KEYS = ("reset_time", "resetTime", "reset_at", "resetAt", "resets_at")
_GROUP_KEYS = ("name", "display_name", "displayName", "group", "title")
_GENERIC_WORDS = {"models", "model", "and", "the", "group", "quota", "limits", "usage", "all"}


@dataclass(frozen=True)
class Bucket:
    """One quota window of one model group."""

    group: str
    window: str
    remaining: float  # 0.0 to 1.0
    reset_at: datetime | None
    models: tuple[str, ...] = ()

    @property
    def empty(self) -> bool:
        return self.remaining <= 0

    def applies_to(self, model: str) -> bool:
        name = model.lower()
        if self.models:
            return any(name == m.lower() or name.startswith(m.lower()) for m in self.models)
        words = [
            w for w in re.findall(r"[a-z0-9.]+", self.group.lower()) if w not in _GENERIC_WORDS
        ]
        return bool(words) and all(w in name for w in words)

    def label(self) -> str:
        return f"{self.group} ({self.window})" if self.window else self.group


def _time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        stamp = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else None


def _model_names(node: Any) -> tuple[str, ...]:
    if not isinstance(node, list):
        return ()
    names = []
    for item in node:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, dict):
            value = item.get("id") or item.get("slug") or item.get("model")
            if isinstance(value, str):
                names.append(value)
    return tuple(names)


def parse_usage(data: Any) -> list[Bucket]:
    """Every quota window in `agy usage --json`, whatever the exact nesting."""
    buckets: list[Bucket] = []

    def walk(node: Any, group: str, models: tuple[str, ...]) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item, group, models)
            return
        if not isinstance(node, dict):
            return
        remaining = None
        for key in _REMAINING_KEYS:
            value = node.get(key)
            if isinstance(value, int | float) and not isinstance(value, bool):
                remaining = value / 100 if "ercent" in key else float(value)
                break
        if remaining is not None:
            reset = next((_time(node.get(k)) for k in _RESET_KEYS if node.get(k)), None)
            window = str(node.get("window") or node.get("id") or "")
            buckets.append(Bucket(group or "agy", window, remaining, reset, models))
            return
        name = next((node[k] for k in _GROUP_KEYS if isinstance(node.get(k), str)), None)
        own_models = _model_names(node.get("models"))
        for key, value in node.items():
            if key != "models":
                walk(value, name or group, own_models or models)

    walk(data, "", ())
    return buckets


def blocking(buckets: list[Bucket], model: str | None) -> list[Bucket]:
    """The used-up windows that stop a run of `model` (None: the CLI's default model)."""
    if model:
        relevant = [b for b in buckets if b.applies_to(model)]
        return [b for b in relevant if b.empty]
    groups: dict[str, list[Bucket]] = {}
    for bucket in buckets:
        groups.setdefault(bucket.group, []).append(bucket)
    # The default model's group is unknown: stop only when every group is used up.
    if groups and all(any(b.empty for b in group) for group in groups.values()):
        return [b for b in buckets if b.empty]
    return []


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
        if call.effort:
            argv += ["--effort", call.effort]
        if call.disable_mcp:
            argv += ["--disable-slash-commands"]
        if call.resume:
            argv += ["--conversation", call.resume]
        if call.schema is not None:
            argv += ["--json-schema", json.dumps(call.schema, separators=(",", ":"))]
        return argv, None

    def usage(self) -> list[Bucket] | None:
        """The quota windows, or None when agy cannot tell (older agy, an API key login)."""
        exe = self.executable()
        if exe is None:
            return None
        result = proc.run(
            [exe, "usage", "--json"], timeout=USAGE_TIMEOUT_S, env=dict(self.base_env)
        )
        data = self.parse_json_text(result.stdout) if result.ok else None
        buckets = parse_usage(data) if data is not None else []
        return buckets or None

    def precheck(self, call: AgentCall) -> AgentResult | None:
        if call.expected_email:
            from . import profiles

            status = profiles.auth_status(self.name, exe=self.executable())
            if status.logged_in is False:
                return AgentResult(
                    self.name,
                    ok=False,
                    error=ErrorKind.AUTH,
                    error_message=(
                        f"agy is not signed in (this project uses {call.expected_email}). "
                        "Run: agy login"
                    ),
                )
            if (
                status.logged_in is True
                and status.email
                and status.email.lower() != call.expected_email.lower()
            ):
                return AgentResult(
                    self.name,
                    ok=False,
                    error=ErrorKind.AUTH,
                    error_message=f"agy is signed in as {status.email}, but this project uses "
                    f"{call.expected_email}. Run: agy logout && agy login",
                )
        buckets = self.usage()
        empty = blocking(buckets or [], call.model)
        if not empty:
            return None
        resets = [b.reset_at for b in empty if b.reset_at]
        names = ", ".join(sorted({b.label() for b in empty}))
        return AgentResult(
            self.name,
            ok=False,
            error=ErrorKind.USAGE_LIMIT,
            error_message=f"agy quota used up: {names}.",
            retry_at=max(resets) if resets else None,
        )

    def run(self, call: AgentCall) -> AgentResult:
        result = super().run(call)
        if result.error == ErrorKind.USAGE_LIMIT and call.model:
            # A 429 is not always a used-up quota: agy also rejects some prompts with it.
            buckets = self.usage()
            relevant = [b for b in buckets or [] if b.applies_to(call.model)]
            if relevant and not any(b.empty for b in relevant):
                result.error = ErrorKind.RATE_LIMIT
                result.retry_at = None
                result.error_message += " (agy usage shows quota left: a short rate limit)"
        return result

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
