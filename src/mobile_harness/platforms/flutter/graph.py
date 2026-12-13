"""Which Dart files a change reaches: the files that import, export or are part of a
changed file, again and again. Read from the import lines only, so it costs no tokens
and runs no Dart."""

from __future__ import annotations

import posixpath
import re
from collections import deque
from pathlib import Path

from ..detect import source_files
from .project import FlutterProject

DIRECTIVE = re.compile(r"^[ \t]*(import|export|part)\b([^;]*);", re.M)
URI = re.compile(r"""['"]([^'"\s]+?\.dart)['"]""")
HEAD_BYTES = 64_000  # imports come first; the rest of a big file does not matter
SYNTHETIC_L10N = "package:flutter_gen/"  # gen-l10n's generated package (no file in the repo)


class DartGraph:
    def __init__(self, project: FlutterProject) -> None:
        self.root = project.root
        self.packages = {p.name: p.dir for p in project.packages}
        self.files: list[str] = []
        self.users: dict[str, set[str]] = {}  # file -> the files that use it
        self.l10n_users: set[str] = set()  # files that import the generated translations
        for path in source_files(project.root, (".dart",)):
            rel = path.relative_to(project.root).as_posix()
            self.files.append(rel)
            try:
                with path.open(encoding="utf-8", errors="replace") as handle:
                    head = handle.read(HEAD_BYTES)
            except OSError:
                continue
            for match in DIRECTIVE.finditer(head):
                keyword, body = match.group(1), match.group(2)
                if SYNTHETIC_L10N in body:
                    self.l10n_users.add(rel)
                for uri in URI.findall(body):
                    target = self.resolve(rel, uri)
                    if target is None or target == rel:
                        continue
                    self.users.setdefault(target, set()).add(rel)
                    if keyword == "part":  # a part and its library are one unit
                        self.users.setdefault(rel, set()).add(target)

    def resolve(self, source: str, uri: str) -> str | None:
        """The repository path an import points at, or None outside the repository."""
        if uri.startswith("dart:"):
            return None
        if uri.startswith("package:"):
            name, _, rest = uri[len("package:") :].partition("/")
            folder = self.packages.get(name)
            if folder is None or not rest:
                return None
            return posixpath.normpath(posixpath.join(folder, "lib", rest))
        if ":" in uri:  # another scheme (file:, http:)
            return None
        joined = posixpath.normpath(posixpath.join(posixpath.dirname(source), uri))
        return None if joined.startswith("../") or joined == ".." else joined

    def reached(self, changed: set[str]) -> set[str]:
        """The changed files and every file that uses them, directly or through others."""
        seen = set(changed)
        queue = deque(changed)
        while queue:
            for user in self.users.get(queue.popleft(), ()):
                if user not in seen:
                    seen.add(user)
                    queue.append(user)
        return seen


def tests_in(files: set[str], prefix: str) -> list[str]:
    """The test files among these, inside one package (its prefix ends with '/')."""
    return sorted(f for f in files if f.startswith(f"{prefix}test/") and f.endswith("_test.dart"))


def all_tests(root: Path, prefix: str) -> list[str]:
    folder = root / prefix / "test" if prefix else root / "test"
    if not folder.is_dir():
        return []
    return sorted(p.relative_to(root).as_posix() for p in source_files(folder, ("_test.dart",)))
