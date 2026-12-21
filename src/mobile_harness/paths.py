"""Where mobile-harness keeps its files, globally and per project."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

PROJECT_DIRNAME = ".mobile-harness"


def global_home() -> Path:
    """Global folder. Override with MOBILE_HARNESS_HOME (used by tests and CI)."""
    env = os.environ.get("MOBILE_HARNESS_HOME")
    return Path(env).expanduser() if env else Path.home() / ".mobile-harness"


def global_config_path() -> Path:
    return global_home() / "config.toml"


def global_state_dir() -> Path:
    return global_home() / "state"


def find_project_root(start: Path | None = None) -> Path | None:
    """The nearest folder (from `start` upwards) that is a git work tree root."""
    here = (start or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        if (folder / ".git").exists():
            return folder
    return None


@dataclass(frozen=True)
class ProjectPaths:
    root: Path

    @property
    def dir(self) -> Path:
        return self.root / PROJECT_DIRNAME

    @property
    def config(self) -> Path:
        return self.dir / "project.toml"

    @property
    def understanding(self) -> Path:
        return self.dir / "understanding.md"

    @property
    def rules(self) -> Path:
        return self.dir / "rules.md"

    @property
    def history(self) -> Path:
        return self.dir / "history.md"

    @property
    def metrics(self) -> Path:
        return self.dir / "metrics.jsonl"

    @property
    def board(self) -> Path:
        return self.dir / "board.json"

    @property
    def log(self) -> Path:
        return self.dir / "log.jsonl"

    @property
    def tasks(self) -> Path:
        return self.dir / "tasks"

    @property
    def tasks_active(self) -> Path:
        return self.tasks / "active"

    @property
    def debug(self) -> Path:
        return self.dir / "debug"

    @property
    def approvals(self) -> Path:
        return self.dir / "approvals"

    def ensure(self) -> ProjectPaths:
        for folder in (self.dir, self.tasks_active, self.debug, self.approvals):
            folder.mkdir(parents=True, exist_ok=True)
        return self

    def new_backup(self, prefix: str) -> Path:
        """A backup path that is not taken yet: backups/<prefix>-<time>[-N]. Not created."""
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        folder = self.dir / "backups"
        path, number = folder / f"{prefix}-{stamp}", 1
        while path.exists():
            number += 1
            path = folder / f"{prefix}-{stamp}-{number}"
        return path
