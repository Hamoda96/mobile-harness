"""Read a project's source files once, so every scanner can share them.

Build output, dependencies and hidden folders are never entered (see
`platforms.detect.SKIP_DIRS`). Very large files are skipped: they are usually generated.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .platforms.detect import source_files

MAX_BYTES = 400_000
TEST_DIR = re.compile(
    r"(?:^|/)(?:test|tests|testing|integration_test|__tests__|testFixtures|\w*Tests?)/"
)
GENERATED = (".g.dart", ".freezed.dart", ".gr.dart", ".config.dart", ".mocks.dart", ".gen.dart")


@dataclass(frozen=True)
class SourceFile:
    rel: str  # path from the project root, with forward slashes
    text: str

    @property
    def name(self) -> str:
        return self.rel.rsplit("/", 1)[-1]

    @property
    def lines(self) -> int:
        return self.text.count("\n") + 1

    @property
    def is_test(self) -> bool:
        return bool(TEST_DIR.search(self.rel))

    @property
    def is_generated(self) -> bool:
        return self.rel.endswith(GENERATED)


class Sources:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._by_suffix: dict[str, list[SourceFile]] = {}
        self._paths: dict[tuple[str, ...], list[str]] = {}

    def _load(self, suffixes: tuple[str, ...]) -> None:
        missing = tuple(s for s in suffixes if s not in self._by_suffix)
        if not missing:
            return
        for suffix in missing:
            self._by_suffix[suffix] = []
        for path in source_files(self.root, missing):
            try:
                if path.stat().st_size > MAX_BYTES:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            item = SourceFile(path.relative_to(self.root).as_posix(), text)
            for suffix in missing:
                if path.name.endswith(suffix):
                    self._by_suffix[suffix].append(item)

    def files(self, *suffixes: str) -> list[SourceFile]:
        self._load(suffixes)
        found = {f.rel: f for s in suffixes for f in self._by_suffix[s]}
        return [found[rel] for rel in sorted(found)]

    def paths(self, *suffixes: str) -> list[str]:
        """Paths only, for files whose content is not needed (layouts, JSON, resources)."""
        key = tuple(suffixes)
        if key not in self._paths:
            self._paths[key] = [
                path.relative_to(self.root).as_posix() for path in source_files(self.root, suffixes)
            ]
        return self._paths[key]

    def main(self, *suffixes: str) -> list[SourceFile]:
        """App code: no tests and no generated files."""
        return [f for f in self.files(*suffixes) if not f.is_test and not f.is_generated]

    def tests(self, *suffixes: str) -> list[SourceFile]:
        return [f for f in self.files(*suffixes) if f.is_test and not f.is_generated]


def plural(n: int, singular: str, many: str | None = None) -> str:
    """'1 file', '3 files'"""
    return f"{n} {singular if n == 1 else (many or singular + 's')}"


def short_list(names: list[str], limit: int = 3) -> str:
    """'a, b, c and 4 more'"""
    shown = ", ".join(names[:limit])
    rest = len(names) - limit
    return f"{shown} and {rest} more" if rest > 0 else shown
