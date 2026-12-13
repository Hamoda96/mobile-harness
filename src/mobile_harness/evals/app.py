"""A fresh copy of a fixture app, ready for a golden task: files, packages, a first commit."""

from __future__ import annotations

import os
import shutil
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .. import config, proc
from ..config.schema import DEFAULT_PROJECT, deep_merge
from ..core import snapshot
from ..paths import ProjectPaths
from ..platforms import quiet
from ..platforms.detect import detect
from .spec import GoldenTask

GIT_ID = (
    "-c",
    "user.name=mobile-harness eval",
    "-c",
    "user.email=eval@mobile-harness.invalid",
    "-c",
    "commit.gpgsign=false",
)
SKIP = shutil.ignore_patterns(
    ".git", ".dart_tool", "build", ".gradle", "node_modules", "Pods", "DerivedData", ".idea"
)


@dataclass
class Prepared:
    ok: bool
    app: Path
    log: list[str] = field(default_factory=list)

    @property
    def message(self) -> str:
        return "\n".join(self.log[-6:])


def remove_tree(path: Path) -> None:
    """Delete a folder, including git's read-only object files (Windows refuses those)."""

    def writable(func, target, _exc) -> None:  # type: ignore[no-untyped-def]
        os.chmod(target, stat.S_IWRITE)
        func(target)

    if not path.exists():
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=writable)
    else:
        shutil.rmtree(path, onerror=writable)


def git(app: Path, *args: str) -> proc.Result:
    return proc.run(["git", *GIT_ID, *args], cwd=app, timeout=120)


def prepare(task: GoldenTask, dest: Path, *, base: Path | None = None) -> Prepared:
    """Copy the fixture (or a prepared base copy) to `dest`, get its packages, commit it.

    Getting packages is the eval's own setup, done once before any agent runs, the way a
    developer clones a project and runs `flutter pub get` or `npm ci`: the agents and the
    checks still never install anything.
    """
    out = Prepared(False, dest)
    if base is not None:
        # The base copy's own .git is left out: each case starts its own history.
        shutil.copytree(base, dest, symlinks=True, ignore=shutil.ignore_patterns(".git"))
    else:
        shutil.copytree(task.fixture, dest, ignore=SKIP)
        for command in task.prepare:
            if shutil.which(command[0]) is None:
                out.log.append(f"{command[0]} is not installed: cannot prepare {task.id}")
                return out
            result = proc.run(command, cwd=dest, env=quiet.ENV, timeout=20 * 60)
            out.log.append(f"$ {' '.join(command)}: exit {result.returncode}")
            if not result.ok:
                out.log.append((result.stderr or result.stdout).strip()[-1500:])
                return out
    if not (dest / ".git").exists():
        for args in (
            ("init", "-q", "-b", "main"),
            ("add", "-A"),
            ("commit", "-q", "-m", f"fixture {task.fixture.name}"),
        ):
            result = git(dest, *args)
            if not result.ok:
                out.log.append(f"git {args[0]} failed: {result.stderr.strip()}")
                return out
    out.ok = True
    return out


def write_config(task: GoldenTask, app: Path, overrides: dict | None = None) -> dict:
    """The project settings a person would get by pressing Enter through setup."""
    paths = ProjectPaths(app)
    platforms = detect(app).platforms or [task.platform]
    cfg = deep_merge(
        DEFAULT_PROJECT,
        {"project": {"platforms": platforms}, "locales": {"supported": task.locales}},
    )
    if overrides:
        cfg = deep_merge(cfg, overrides)
    paths.ensure()
    snapshot.ensure_excluded(app)
    config.save_project(cfg, paths)
    return cfg
