"""Split shell commands into simple parts the policy can judge.

This is deliberately conservative: when a command is too clever to parse (eval,
command substitution...), every word in it is still checked.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field

_SEPARATORS = re.compile(r"\|\||&&|;|\||\n|&(?!>)|\$\(|`|\)")
_REDIRECT = re.compile(r"(?:^|\s)(?:\d?>>?|&>>?)\s*([^\s;&|]+)")
_ENV_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_WRAPPERS = {"sudo", "doas", "env", "nohup", "time", "nice", "command", "builtin", "exec", "xargs"}
_SHELLS = {"sh", "bash", "zsh", "fish", "dash", "ksh", "pwsh", "powershell", "cmd", "cmd.exe"}


@dataclass
class Segment:
    text: str
    words: list[str]
    program: str = ""
    args: list[str] = field(default_factory=list)
    wrappers: list[str] = field(default_factory=list)


@dataclass
class ParsedCommand:
    raw: str
    segments: list[Segment]
    redirect_targets: list[str]
    all_words: list[str]
    tricky: bool  # eval, command substitution, nested shells...


def _split_words(text: str) -> list[str]:
    try:
        return shlex.split(text, posix=True)
    except ValueError:
        return text.split()


def _program_name(word: str) -> str:
    name = word.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def parse(command: str) -> ParsedCommand:
    segments: list[Segment] = []
    tricky = bool(re.search(r"\$\(|`|\beval\b|\bsource\b|<\(", command))
    for chunk in _SEPARATORS.split(command):
        chunk = chunk.strip().lstrip("(").strip()
        if not chunk:
            continue
        words = _split_words(chunk)
        rest = list(words)
        wrappers = []
        while rest and (_ENV_ASSIGNMENT.match(rest[0]) or _program_name(rest[0]) in _WRAPPERS):
            if not _ENV_ASSIGNMENT.match(rest[0]):
                wrappers.append(_program_name(rest[0]))
            rest.pop(0)
            while rest and rest[0].startswith("-") and wrappers and wrappers[-1] != "xargs":
                rest.pop(0)
        program = _program_name(rest[0]) if rest else ""
        args = rest[1:]
        if (
            program in _SHELLS
            and len(args) >= 2
            and args[0] in ("-c", "-lc", "-ic", "/c", "-Command")
        ):
            tricky = True
            inner = parse(args[1])
            segments.extend(inner.segments)
            continue
        segments.append(Segment(chunk, words, program, args, wrappers))
    targets = [match.group(1).strip("'\"") for match in _REDIRECT.finditer(command)]
    targets = [t for t in targets if t not in ("/dev/null", "&1", "&2", "1", "2")]
    all_words = [word for segment in segments for word in segment.words]
    return ParsedCommand(command, segments, targets, all_words, tricky)
