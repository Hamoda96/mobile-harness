"""Debug log for early versions: one JSON line per event, one file per day.

Files live in `.mobile-harness/debug/YYYY-MM-DD.jsonl`, are git-ignored, have secrets
removed, and are deleted after `debug.retention_days`. Turn the log off with
`debug.enabled = false`; nothing is ever sent anywhere.
"""

from __future__ import annotations

import json
import platform
import sys
import zipfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import __version__
from .redact import redact, redact_obj

# Kinds of events, so reports can be filtered.
KINDS = (
    "decision",  # a choice the user made (approve plan, waive QA, allow commit...)
    "agent_run",  # one call to a provider CLI
    "transition",  # task state change
    "check",  # a zero-token gate (compile, lint, tests, detectors)
    "fallback",  # a role moved to another provider
    "guard",  # the guard denied or allowed something notable
    "snapshot",  # a working-tree snapshot was taken
    "error",  # anything unexpected
    "note",
)


def _now() -> datetime:
    return datetime.now(UTC)


class DebugLog:
    def __init__(self, folder: Path, *, enabled: bool = True, retention_days: int = 14) -> None:
        self.folder = folder
        self.enabled = enabled
        self.retention_days = retention_days

    def _file_for(self, day: date) -> Path:
        return self.folder / f"{day.isoformat()}.jsonl"

    def event(self, kind: str, **fields: Any) -> None:
        if not self.enabled:
            return
        now = _now()
        record = {"ts": now.isoformat(timespec="milliseconds"), "kind": kind}
        record.update(redact_obj(fields))
        self.folder.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, default=str)
        with self._file_for(now.date()).open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def files(self) -> list[Path]:
        if not self.folder.is_dir():
            return []
        return sorted(self.folder.glob("????-??-??.jsonl"))

    def clean(self, keep_days: int | None = None) -> int:
        """Delete day files older than the retention period. Returns how many were deleted."""
        keep = self.retention_days if keep_days is None else keep_days
        cutoff = _now().date() - timedelta(days=keep)
        removed = 0
        for path in self.files():
            try:
                day = date.fromisoformat(path.stem)
            except ValueError:
                continue
            if day < cutoff:
                path.unlink(missing_ok=True)
                removed += 1
        return removed

    def report(self, out: Path, *, days: int = 3, extra: dict[str, Any] | None = None) -> Path:
        """Zip the last `days` of logs and an environment summary. Emails are masked too."""
        cutoff = _now().date() - timedelta(days=days - 1)
        summary = {
            "mobile_harness": __version__,
            "python": sys.version.split()[0],
            "os": platform.platform(),
            "generated_at": _now().isoformat(timespec="seconds"),
            **(extra or {}),
        }
        out.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr(
                "summary.json",
                json.dumps(redact_obj(summary, emails=True), indent=2, ensure_ascii=False),
            )
            for path in self.files():
                try:
                    day = date.fromisoformat(path.stem)
                except ValueError:
                    continue
                if day >= cutoff:
                    text = path.read_text(encoding="utf-8", errors="replace")
                    bundle.writestr(f"debug/{path.name}", redact(text, emails=True))
        return out
