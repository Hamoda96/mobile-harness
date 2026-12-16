"""What every provider (Claude Code, Codex, Antigravity) must do."""

from __future__ import annotations

import json
import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar

from .. import proc
from ..core.ledger import Usage
from .errors import ErrorKind, classify, parse_retry_at
from .schemas import validate_json

READ_ONLY_COMMANDS = (
    "git status",
    "git diff",
    "git log",
    "git show",
    "git ls-files",
    "git blame",
    "mobile-harness map",  # code map lookups; the guard refuses its other actions
)


@dataclass
class AgentCall:
    role: str  # planner | implementer | qa | lead
    prompt: str  # the full instructions for this turn
    cwd: Path  # project root
    work_dir: Path  # private folder for this call's files (schema, last message)
    write: bool = False  # may the agent edit files?
    model: str | None = None
    schema: dict[str, Any] | None = None  # the JSON the answer must match
    resume: str | None = None  # session to continue (same provider only)
    timeout_s: float = 30 * 60
    allowed_commands: tuple[str, ...] = READ_ONLY_COMMANDS
    allowed_tools: tuple[str, ...] = ()  # MCP tools it may use without asking
    disable_mcp: bool = False  # skip loading MCP server tool schemas to save input tokens
    effort: str | None = None  # optional reasoning effort hint: low | medium | high
    env: dict[str, str] = field(default_factory=dict)
    profile: str = ""  # selected profile id from [provider_profiles.<provider>], "" = CLI default
    expected_email: str = ""  # expected signed-in email (verified before a run when set)


@dataclass
class AgentResult:
    provider: str
    ok: bool
    text: str = ""
    data: dict[str, Any] | None = None
    session_id: str | None = None
    usage: Usage = field(default_factory=Usage)
    duration_s: float = 0.0
    error: ErrorKind | None = None
    error_message: str = ""
    retry_at: datetime | None = None
    exit_code: int = 0
    denials: list[Any] = field(default_factory=list)  # actions the CLI refused


class Provider(ABC):
    name: ClassVar[str]
    vendor: ClassVar[str]
    binary: ClassVar[str]
    # Environment for every run: no telemetry, no update checks, no colour codes.
    base_env: ClassVar[dict[str, str]] = {"NO_COLOR": "1"}

    def executable(self) -> str | None:
        return shutil.which(self.binary)

    def version(self) -> str | None:
        exe = self.executable()
        if not exe:
            return None
        result = proc.run([exe, "--version"], timeout=30)
        return result.stdout.strip().splitlines()[0] if result.ok and result.stdout else None

    def help_text(self, *args: str) -> str:
        exe = self.executable()
        if not exe:
            return ""
        result = proc.run([exe, *args, "--help"], timeout=30)
        return result.stdout + result.stderr

    @abstractmethod
    def command(self, call: AgentCall, exe: str) -> tuple[list[str], str | None]:
        """The argv to run and the text to send on stdin."""

    @abstractmethod
    def parse(self, call: AgentCall, result: proc.Result) -> AgentResult:
        """Turn the CLI output into an AgentResult."""

    def required_flags(self) -> dict[str, tuple[str, ...]]:
        """Flags this adapter relies on, by subcommand ('' for the top level)."""
        return {}

    def precheck(self, call: AgentCall) -> AgentResult | None:
        """A failed result when the run cannot work (a used-up quota), without running it."""
        return None

    def run(self, call: AgentCall) -> AgentResult:
        exe = self.executable()
        if exe is None:
            return AgentResult(
                self.name,
                ok=False,
                error=ErrorKind.NOT_INSTALLED,
                error_message=f"`{self.binary}` was not found on PATH.",
            )
        call.work_dir.mkdir(parents=True, exist_ok=True)
        argv, stdin = self.command(call, exe)
        env = {**self.base_env, **call.env}
        result = proc.run(argv, cwd=call.cwd, env=env, timeout=call.timeout_s, input_text=stdin)
        if result.timed_out:
            return AgentResult(
                self.name,
                ok=False,
                duration_s=result.duration_s,
                error=ErrorKind.TIMEOUT,
                error_message=f"No answer after {int(call.timeout_s // 60)} minutes.",
                exit_code=result.returncode,
            )
        out = self.parse(call, result)
        out.duration_s = result.duration_s
        out.exit_code = result.returncode
        if out.ok and call.schema is not None:
            problems = validate_json(out.data, call.schema) if out.data is not None else ["empty"]
            if problems:
                out.ok = False
                out.error = ErrorKind.BAD_OUTPUT
                out.error_message = "The answer did not match the required format: " + "; ".join(
                    problems[:5]
                )
        return out

    # ---- helpers for subclasses -----------------------------------------------------

    def failure(self, message: str, *, usage: Usage | None = None, **extra: Any) -> AgentResult:
        kind = classify(message)
        return AgentResult(
            self.name,
            ok=False,
            error=kind,
            error_message=message.strip()[:2000],
            retry_at=parse_retry_at(message) if kind != ErrorKind.UNKNOWN else None,
            usage=usage or Usage(),
            **extra,
        )

    @staticmethod
    def parse_json_text(text: str) -> dict[str, Any] | None:
        """Parse a JSON object, also when it is wrapped in a ```json fence or extra text."""
        text = (text or "").strip()
        if not text:
            return None
        candidates = [text]
        if "```" in text:
            for block in text.split("```")[1::2]:
                candidates.append(block.removeprefix("json").strip())
        start, end = text.find("{"), text.rfind("}")
        if 0 <= start < end:
            candidates.append(text[start : end + 1])
        for candidate in candidates:
            try:
                value = json.loads(candidate)
            except ValueError:
                continue
            if isinstance(value, dict):
                return value
        return None
