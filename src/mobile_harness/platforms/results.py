"""What a platform's zero-token checks and devices found: shared by Android and iOS."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Problem:
    kind: str  # compile | test | lint | style | task | environment | crash
    message: str
    file: str | None = None
    line: int | None = None

    def short(self) -> str:
        where = f"{self.file}:{self.line} " if self.file and self.line else ""
        return f"[{self.kind}] {where}{self.message}".strip()


@dataclass
class CheckResult:
    status: str  # PASS | FAIL | ENVIRONMENT | SKIPPED
    plan: Any  # the platform's plan; it lists its steps in .tasks
    problems: list[Problem]
    duration_s: float
    output_tail: str = ""
    notes: list[str] = field(default_factory=list)  # reported, never sent back to agents
    unit: str = "Gradle tasks"  # what plan.tasks counts, for the summary
    # Picture differences (Flutter goldens): shown in the report, never enforced.
    screenshots: dict[str, Any] | None = None

    def summary(self, limit: int = 20) -> str:
        if self.status == "PASS":
            lines = [f"All checks passed ({len(self.plan.tasks)} {self.unit})."]
        elif self.status == "SKIPPED":
            lines = ["Nothing to check."]
        else:
            lines = [f"Checks: {self.status}. {len(self.problems)} problem(s)."]
            lines += [f"- {p.short()}" for p in self.problems[:limit]]
            if len(self.problems) > limit:
                lines.append(f"- ... and {len(self.problems) - limit} more")
        lines += [f"Note: {note}" for note in self.notes]
        return "\n".join(lines)


@dataclass
class Crash:
    process: str
    exception: str
    at: str  # the first frame in the app's own code, else the top frame
    lines: list[str] = field(default_factory=list)

    def short(self) -> str:
        return f"{self.exception} at {self.at}" if self.at else self.exception


@dataclass
class SmokeResult:
    status: str  # PASS | FAIL | SKIPPED
    message: str
    crash: Crash | None = None


@dataclass
class DeviceTarget:
    """The device or simulator a job uses, chosen before anything runs on it."""

    platform: str  # android | ios
    ident: str  # the adb serial, or the simulator's UDID
    label: str  # as the user knows it: "Pixel 8", "iPhone 17 (iOS 26.0)"
    lock: Any  # Path of the lock held while anything runs on it


@dataclass
class Installed:
    """The current build, installed on a device (or why not)."""

    ok: bool
    message: str
    app_id: str = ""  # the package name or bundle id
    process: str = ""  # iOS: the app's executable, for its crash reports
