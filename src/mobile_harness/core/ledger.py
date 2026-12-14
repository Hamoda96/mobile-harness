"""Token and cost ledger: one JSON line per agent run, kept after tasks are deleted."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .tasks import now_iso


@dataclass
class Usage:
    input_tokens: int = 0  # not counting cache reads
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float | None = None

    @property
    def billable_tokens(self) -> int:
        """Tokens counted against a task budget. Cache reads are cheap and not counted."""
        return self.input_tokens + self.output_tokens + self.cache_write_tokens

    def __add__(self, other: Usage) -> Usage:
        cost = None
        if self.cost_usd is not None or other.cost_usd is not None:
            cost = (self.cost_usd or 0.0) + (other.cost_usd or 0.0)
        return Usage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
            cost,
        )


@dataclass
class Run:
    task_id: str | None
    role: str
    provider: str
    model: str | None
    status: str  # ok | failed | limit | timeout | blocked
    duration_s: float
    usage: Usage = field(default_factory=Usage)
    session_id: str | None = None
    profile: str = ""
    at: str = field(default_factory=now_iso)


class Ledger:
    def __init__(self, path: Path) -> None:
        self.path = path

    def record(self, run: Run) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(asdict(run), ensure_ascii=False) + "\n")

    def runs(self, task_id: str | None = None) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if task_id is None or item.get("task_id") == task_id:
                out.append(item)
        return out

    def total(self, task_id: str) -> Usage:
        total = Usage()
        for item in self.runs(task_id):
            total = total + Usage(**item.get("usage", {}))
        return total
