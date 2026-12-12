"""Snapshots of the working tree: no commits, and your branch and index are never touched.

A snapshot is a git tree hash of every file git would see (tracked and untracked,
respecting .gitignore). It is built with a temporary index file, so `git status`,
your staged changes and your branch stay exactly as they were.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .. import proc

LARGE_FILE_BYTES = 50 * 1024 * 1024
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


class GitError(RuntimeError):
    pass


def git(
    root: Path,
    *args: str,
    env: dict[str, str] | None = None,
    input_text: str | None = None,
    check: bool = True,
) -> proc.Result:
    result = proc.run(
        ["git", "-c", "core.quotepath=false", *args], cwd=root, env=env, input_text=input_text
    )
    if check and not result.ok:
        detail = (result.stderr or result.stdout).strip()
        raise GitError(f"git {' '.join(args[:2])} failed: {detail}")
    return result


def head(root: Path) -> str | None:
    result = git(root, "rev-parse", "--verify", "-q", "HEAD^{commit}", check=False)
    if not result.ok:
        return None
    return result.stdout.strip() or None


def global_git_value(key: str) -> str:
    """A value from your global git config ("" when it is not set)."""
    result = proc.run(["git", "config", "--global", "--get", key])
    return result.stdout.strip() if result.ok else ""


def git_path(root: Path, name: str) -> Path:
    out = git(root, "rev-parse", "--git-path", name).stdout.strip()
    path = Path(out)
    return path if path.is_absolute() else root / path


def ensure_excluded(root: Path, pattern: str = "/.mobile-harness/") -> bool:
    """Add `pattern` to .git/info/exclude (local only, never committed). True if added."""
    exclude = git_path(root, "info/exclude")
    exclude.parent.mkdir(parents=True, exist_ok=True)
    text = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    if pattern in text.splitlines():
        return False
    prefix = "" if not text or text.endswith("\n") else "\n"
    exclude.write_text(f"{text}{prefix}{pattern}\n", encoding="utf-8")
    return True


def _large_untracked(root: Path, env: dict[str, str]) -> list[str]:
    out = git(root, "ls-files", "--others", "--exclude-standard", "-z", env=env).stdout
    large = []
    for rel in filter(None, out.split("\0")):
        try:
            if (root / rel).stat().st_size > LARGE_FILE_BYTES:
                large.append(rel)
        except OSError:
            continue
    return large[:200]


def write_tree(root: Path) -> str:
    """Return the tree hash of the current working tree. Large untracked files are skipped,
    and so is .mobile-harness/ (its own files are never part of a snapshot)."""
    ensure_excluded(root)
    with tempfile.TemporaryDirectory(prefix="mobile-harness-index-") as tmp:
        index = Path(tmp) / "index"
        real_index = git_path(root, "index")
        if real_index.exists():
            # copy2 keeps the index's mtime: git's racy-entry check compares file times with
            # it, so a same-size edit made in the same second is still seen.
            shutil.copy2(real_index, index)
        env = {"GIT_INDEX_FILE": str(index), "GIT_OPTIONAL_LOCKS": "0"}
        pathspec = ["."] + [f":(exclude,literal){rel}" for rel in _large_untracked(root, env)]
        git(root, "add", "-A", "--", *pathspec, env=env)
        return git(root, "write-tree", env=env).stdout.strip()


@dataclass(frozen=True)
class Change:
    status: str  # A (added), M (modified), D (deleted), T (type changed)
    path: str


def changed_files(root: Path, old: str, new: str) -> list[Change]:
    if old == new:
        return []
    out = git(root, "diff", "--name-status", "--no-renames", "-z", old, new).stdout
    parts = [part for part in out.split("\0") if part]
    return [Change(parts[i][0], parts[i + 1]) for i in range(0, len(parts) - 1, 2)]


def diff(root: Path, old: str, new: str, *paths: str) -> str:
    """A patch from `old` to `new` that `git apply` understands (binary files included)."""
    args = ["diff", "--binary", "--no-color", "--no-ext-diff", old, new]
    if paths:
        args += ["--", *paths]
    return git(root, *args).stdout


def diff_stat(root: Path, old: str, new: str) -> str:
    return git(root, "diff", "--stat", "--no-color", old, new).stdout


@dataclass
class RollbackResult:
    restored: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)  # your own edits kept in the task

    @property
    def clean(self) -> bool:
        return not self.conflicts


def rollback(
    root: Path, base: str, agent: str, *, dry_run: bool = False, keep: Iterable[str] = ()
) -> RollbackResult:
    """Undo the agent's changes (from `base` to `agent`) in the working tree only.

    Files you changed after the agent finished are left alone and reported as conflicts.
    The files in `keep` (your own edits that you kept in the task) are left alone too.
    The index and the branch are not touched.
    """
    result = RollbackResult()
    current = write_tree(root)
    touched_since = {change.path for change in changed_files(root, agent, current)}
    kept = set(keep)
    to_restore: list[str] = []
    for change in changed_files(root, base, agent):
        if change.path in kept:
            result.kept.append(change.path)
        elif change.path in touched_since:
            result.conflicts.append(change.path)
        elif change.status == "A":
            result.deleted.append(change.path)
        else:
            to_restore.append(change.path)
    result.restored = to_restore
    if dry_run:
        return result
    for rel in result.deleted:
        target = root / rel
        if target.is_file() or target.is_symlink():
            target.unlink()
            _remove_empty_parents(root, target.parent)
    for start in range(0, len(to_restore), 100):
        chunk = to_restore[start : start + 100]
        git(root, "restore", f"--source={base}", "--worktree", "--", *chunk)
    return result


def _remove_empty_parents(root: Path, folder: Path) -> None:
    root = root.resolve()
    folder = folder.resolve()
    while folder != root and root in folder.parents:
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


def is_git_repo(root: Path) -> bool:
    return git(root, "rev-parse", "--is-inside-work-tree", check=False).stdout.strip() == "true"


def git_version() -> tuple[int, ...]:
    """(2, 43, 0) for "git version 2.43.0" (also "2.39.5 (Apple Git-154)"); () if missing."""
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", proc.run(["git", "--version"]).stdout)
    if not match:
        return ()
    return tuple(int(part) for part in match.groups() if part is not None)
