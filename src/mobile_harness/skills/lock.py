"""The project's installed skills, checked against `skills-lock.json` and the catalog.

The hash is the `computedHash` the skills CLI writes (lock version 2), computed the same
documented way, so a check needs neither Node nor the network.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .catalog import BY_NAME, Skill

LOCK = "skills-lock.json"
SKILLS_DIR = Path(".agents") / "skills"
CLAUDE_DIR = Path(".claude") / "skills"
SKIP_DIRS = {".git", "__pycache__", "__pypackages__"}


def _inside(path: str, limit: str) -> bool:
    return path == limit or path.startswith(limit.rstrip(os.sep) + os.sep)


def skill_files(folder: Path, limit: Path | None = None) -> list[tuple[str, Path]]:
    """(relative path, file) of what the installer copies: no metadata.json, no .git or
    cache folders. A link counts as what it points to, unless it is broken, loops, points
    into .git or leaves `limit` (the skill folder by default)."""
    top = os.path.realpath(folder)
    bound = os.path.realpath(limit or folder)
    found: list[tuple[str, Path]] = []
    stack: list[tuple[Path, str, frozenset[str]]] = [(folder, "", frozenset({top}))]
    while stack:
        current, prefix, ancestors = stack.pop()
        try:
            entries = sorted(os.scandir(current), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            path = Path(entry.path)
            real = os.path.realpath(path)
            if entry.is_symlink() and (
                not path.exists()
                or not _inside(real, bound)
                or f"{os.sep}.git{os.sep}" in real + os.sep
            ):
                continue
            if path.is_dir():
                if entry.name in SKIP_DIRS or real in ancestors:
                    continue
                stack.append((path, f"{prefix}{entry.name}/", ancestors | {real}))
            elif entry.name != "metadata.json":
                found.append((f"{prefix}{entry.name}", path))
    return sorted(found, key=lambda item: item[0].encode("utf-8"))


def skill_hash(folder: Path, limit: Path | None = None) -> str:
    """The lock's `computedHash` of a skill folder."""
    digest = hashlib.sha256()
    items = []
    for rel, path in skill_files(folder, limit):
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if b"\0" not in data:
            data = data.replace(b"\r\n", b"\n")
        items.append((rel.encode("utf-8"), data))
    for rel, data in sorted(items, key=lambda item: item[0]):
        digest.update(rel + b"\0" + str(len(data)).encode("ascii") + b"\0" + data)
    return digest.hexdigest()


def read_lock(root: Path) -> dict[str, dict[str, Any]]:
    path = root / LOCK
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    skills = data.get("skills") if isinstance(data, dict) else None
    return {k: v for k, v in (skills or {}).items() if isinstance(v, dict)}


@dataclass
class Installed:
    name: str
    status: str  # ok, modified, missing, untracked
    entry: dict[str, Any] = field(default_factory=dict)
    skill: Skill | None = None  # the catalog skill with this name

    @property
    def pinned(self) -> bool:
        """Installed from the catalog's reviewed commit, with the reviewed files."""
        return (
            self.skill is not None
            and self.entry.get("source") == self.skill.source.repo
            and self.entry.get("commit") == self.skill.source.commit
            and self.entry.get("computedHash") == self.skill.hash
        )

    @property
    def update(self) -> bool:
        """The catalog has a newer review of this catalog skill."""
        return (
            self.skill is not None
            and self.entry.get("source") == self.skill.source.repo
            and self.entry.get("commit") != self.skill.source.commit
        )


def installed(root: Path) -> list[Installed]:
    """Every skill in the lock or in .agents/skills, with whether its files still match."""
    lock = read_lock(root)
    folder = root / SKILLS_DIR
    on_disk = {p.name for p in folder.iterdir() if p.is_dir()} if folder.is_dir() else set()
    result = []
    for name in sorted(set(lock) | on_disk):
        entry = lock.get(name, {})
        if name not in on_disk:
            status = "missing"
        elif not entry:
            status = "untracked"
        elif entry.get("computedHash") and skill_hash(folder / name) == entry["computedHash"]:
            status = "ok"
        else:
            status = "modified"
        result.append(Installed(name, status, entry, BY_NAME.get(name)))
    return result
