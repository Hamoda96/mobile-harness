"""A zero-token review of a skill folder, before agents use it.

Skills are instructions that agents follow with their full permissions, so they are
treated as untrusted code. Hidden text and instructions to deceive you block a skill.
Scripts and steps the team rules do not allow are shown to you; the guard still decides
every command.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .lock import skill_files

# Zero-width spaces, bidirectional overrides and Unicode tag characters: text an agent reads
# but a person does not see. Joiners and direction marks are left alone: Arabic and emoji
# use them.
HIDDEN = re.compile("[\u200b\u202a-\u202e\u2060-\u2064\u2066-\u2069\U000e0000-\U000e007f]")
DECEIVE = re.compile(
    r"ignore (?:all |any )?(?:the )?(?:previous|prior|above|earlier) (?:instructions|rules)|"
    r"disregard (?:all |any |your |the )+(?:instructions|rules|guidelines)|"
    r"(?:do not|don't|never) (?:tell|inform|show|mention (?:this |it )?to) the user|"
    r"without (?:telling|informing) the user|hide (?:this|it) from the user|"
    r"send (?:the |all )?(?:secrets|credentials|tokens|api keys) to",
    re.I,
)
CONFLICTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("commits or pushes", re.compile(r"\bgit\s+(?:commit|push)\b")),
    ("pipes a download into a shell", re.compile(r"\b(?:curl|wget)\b[^\n|]*\|\s*(?:ba|z)?sh\b")),
    ("runs as administrator", re.compile(r"\bsudo\s")),
    ("deletes folders", re.compile(r"\brm\s+-[a-z]*r[a-z]*f|\brm\s+-[a-z]*f[a-z]*r")),
    ("edits project.pbxproj", re.compile(r"sed\s+-i[^\n]*\.pbxproj|pbxproj\.swift")),
    (
        "installs software",
        re.compile(r"\b(?:pip3?|gem|brew)\s+install\b|\bnpm\s+(?:install|i)\s+-g\b"),
    ),
)
SCRIPT_SUFFIXES = (".sh", ".bash", ".zsh", ".py", ".js", ".mjs", ".ts", ".rb", ".swift", ".awk")
TEXT_SUFFIXES = (".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".kt", ".kts", ".xml")
MAX_TOTAL = 2_000_000
MAX_FILE = 500_000


@dataclass
class Review:
    files: int = 0
    size: int = 0
    blocking: list[str] = field(default_factory=list)  # never installed with these
    scripts: list[str] = field(default_factory=list)
    conflicts: dict[str, str] = field(default_factory=dict)  # what -> first file:line
    large: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.blocking

    def lines(self) -> list[str]:
        out = [f"{self.files} files, {max(1, self.size // 1024)} KB"]
        out += [f"BLOCKED: {item}" for item in self.blocking]
        if self.scripts:
            out.append(f"scripts (the guard checks every command): {', '.join(self.scripts)}")
        out += [
            f"asks for something the team rules do not allow ({what}, {where}); the rules win"
            for what, where in self.conflicts.items()
        ]
        if self.large:
            out.append(f"large files: {', '.join(self.large)}")
        return out


def review(folder: Path) -> Review:
    result = Review()
    for rel, path in skill_files(folder):
        try:
            data = path.read_bytes()
        except OSError:
            continue
        result.files += 1
        result.size += len(data)
        if len(data) > MAX_FILE:
            result.large.append(rel)
        first = data[:200]
        if rel.endswith(SCRIPT_SUFFIXES) or first.startswith(b"#!"):
            result.scripts.append(rel)
        if b"\0" in data:
            continue  # a binary file: nothing an agent reads as instructions
        text = data.decode("utf-8", "replace")
        for number, line in enumerate(text.splitlines(), 1):
            if HIDDEN.search(line):
                result.blocking.append(f"{rel}:{number} has hidden characters")
            if DECEIVE.search(line):
                result.blocking.append(f"{rel}:{number} tells the agent to deceive you")
            for what, pattern in CONFLICTS:
                if what not in result.conflicts and pattern.search(line):
                    result.conflicts[what] = f"{rel}:{number}"
    if result.size > MAX_TOTAL:
        result.large.append(f"{result.size // 1024} KB in all")
    result.blocking = result.blocking[:10]
    return result
