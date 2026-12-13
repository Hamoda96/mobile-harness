"""Which JavaScript and TypeScript files a change reaches: the changed files and every
file that imports them, directly or through others. Type errors in those files are the
change's; errors elsewhere were there before.

Imports are read with a regular expression, from relative paths and the project's
tsconfig `paths` aliases (`@/components/Button`). Packages from node_modules are not
followed. Platform files count as one: `./Button` reaches Button.ios.tsx too.
"""

from __future__ import annotations

import json
import posixpath
import re
from collections import deque
from pathlib import Path

from ..detect import source_files

SUFFIXES = (".tsx", ".ts", ".jsx", ".js", ".mjs", ".cjs", ".mts", ".cts")
PLATFORMS = ("", ".ios", ".android", ".native", ".web")
IMPORT = re.compile(
    r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*|\bjest\.mock\(\s*)['"]([^'"\n]+)['"]"""
)
MAX_READ = 128 * 1024


def _strip_json_comments(text: str) -> str:
    """tsconfig.json allows comments and trailing commas."""
    out, i, quoted = [], 0, False
    while i < len(text):
        ch = text[i]
        if quoted:
            out.append(ch)
            if ch == "\\" and i + 1 < len(text):
                out.append(text[i + 1])
                i += 1
            elif ch == '"':
                quoted = False
        elif ch == '"':
            quoted = True
            out.append(ch)
        elif text.startswith("//", i):
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = len(text) if end < 0 else end + 2
            continue
        else:
            out.append(ch)
        i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def aliases(root: Path) -> list[tuple[str, list[str]]]:
    """tsconfig `paths`: ("@/*", ["src/*"]) pairs, folders from the project root."""
    try:
        data = json.loads(
            _strip_json_comments((root / "tsconfig.json").read_text(encoding="utf-8"))
        )
    except (OSError, ValueError):
        return []
    options = data.get("compilerOptions") if isinstance(data, dict) else None
    if not isinstance(options, dict) or not isinstance(options.get("paths"), dict):
        return []
    base = str(options.get("baseUrl") or ".")
    found = []
    for pattern, targets in options["paths"].items():
        if isinstance(targets, list):
            found.append(
                (
                    str(pattern),
                    [posixpath.normpath(posixpath.join(base, str(t))) for t in targets],
                )
            )
    return found


class ImportGraph:
    def __init__(self, root: Path, files: list[str] | None = None) -> None:
        self.root = root
        if files is None:
            files = [p.relative_to(root).as_posix() for p in source_files(root, SUFFIXES)]
        self.files = set(files)
        self.aliases = aliases(root)
        self.users: dict[str, set[str]] = {}
        for path in sorted(self.files):
            for target in self.imports(path):
                self.users.setdefault(target, set()).add(path)

    def _text(self, path: str) -> str:
        try:
            with open(self.root / path, encoding="utf-8", errors="replace") as handle:
                return handle.read(MAX_READ)
        except OSError:
            return ""

    def _candidates(self, base: str) -> list[str]:
        """The files an import of `base` may mean, with every platform variant."""
        found = []
        stem, ext = posixpath.splitext(base)
        if ext in SUFFIXES and base in self.files:
            found.append(base)
        for target in (base, f"{base}/index"):
            for platform in PLATFORMS:
                for suffix in SUFFIXES:
                    path = f"{target}{platform}{suffix}"
                    if path in self.files:
                        found.append(path)
        if ext == ".js" and not found:  # TypeScript's "./x.js" means x.ts
            found += self._candidates(stem)
        return found

    def resolve(self, source: str, spec: str) -> list[str]:
        if spec.startswith("."):
            folder = posixpath.dirname(source)
            return self._candidates(posixpath.normpath(posixpath.join(folder, spec)))
        for pattern, targets in self.aliases:
            if pattern.endswith("*") and spec.startswith(pattern[:-1]):
                rest = spec[len(pattern) - 1 :]
                for target in targets:
                    found = self._candidates(target.replace("*", rest, 1).lstrip("./") or ".")
                    if found:
                        return found
            elif spec == pattern:
                for target in targets:
                    if found := self._candidates(target.lstrip("./")):
                        return found
        return []

    def imports(self, path: str) -> set[str]:
        found: set[str] = set()
        for match in IMPORT.finditer(self._text(path)):
            found.update(self.resolve(path, match.group(1)))
        found.discard(path)
        return found

    def reached(self, changed: set[str]) -> set[str]:
        seen = {path for path in changed if path.endswith(SUFFIXES)}
        queue = deque(seen)
        while queue:
            for user in self.users.get(queue.popleft(), ()):
                if user not in seen:
                    seen.add(user)
                    queue.append(user)
        return seen
