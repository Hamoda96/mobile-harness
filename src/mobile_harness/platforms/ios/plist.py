"""A reader for old-style ASCII property lists, the format of Xcode's project.pbxproj.

    { key = value; list = ( a, "b c", ); }

Strings may be bare or quoted; comments are /* ... */ and // .... Any syntax error
raises ParseError, which is also how a broken project file is caught after a change.
"""

from __future__ import annotations

import re
from typing import Any

_SPACE = re.compile(r"(?:\s+|//[^\n]*|/\*.*?\*/)*", re.S)
_BARE = re.compile(r"(?:[A-Za-z0-9_$+:.\-]|/(?![/*]))+")
_QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"', re.S)
_DATA = re.compile(r"<([0-9A-Fa-f\s]*)>")
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "'": "'", "0": "\0"}


class ParseError(ValueError):
    pass


def parse(text: str) -> Any:
    """Parse a whole document. Raises ParseError."""
    reader = _Reader(text)
    value = reader.value()
    reader.skip()
    if reader.pos != len(text):
        raise reader.error("unexpected text after the end")
    return value


def _unescape(raw: str) -> str:
    if "\\" not in raw:
        return raw
    out: list[str] = []
    i = 0
    while i < len(raw):
        char = raw[i]
        if char != "\\" or i + 1 == len(raw):
            out.append(char)
            i += 1
            continue
        nxt = raw[i + 1]
        if nxt == "U" and re.fullmatch(r"[0-9A-Fa-f]{4}", raw[i + 2 : i + 6]):
            out.append(chr(int(raw[i + 2 : i + 6], 16)))
            i += 6
        else:
            out.append(_ESCAPES.get(nxt, nxt))
            i += 2
    return "".join(out)


class _Reader:
    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0

    def error(self, what: str) -> ParseError:
        line = self.text.count("\n", 0, self.pos) + 1
        return ParseError(f"line {line}: {what}")

    def skip(self) -> None:
        match = _SPACE.match(self.text, self.pos)
        self.pos = match.end() if match else self.pos

    def peek(self) -> str:
        return self.text[self.pos] if self.pos < len(self.text) else ""

    def expect(self, char: str) -> None:
        self.skip()
        if self.peek() != char:
            found = self.peek() or "the end"
            raise self.error(f"expected '{char}', found '{found}'")
        self.pos += 1

    def value(self) -> Any:
        self.skip()
        char = self.peek()
        if char == "{":
            return self.dictionary()
        if char == "(":
            return self.array()
        if char == '"':
            match = _QUOTED.match(self.text, self.pos)
            if not match:
                raise self.error("unclosed quote")
            self.pos = match.end()
            return _unescape(match.group(1))
        if char == "<":
            match = _DATA.match(self.text, self.pos)
            if not match:
                raise self.error("bad data value")
            self.pos = match.end()
            return bytes.fromhex(re.sub(r"\s", "", match.group(1)))
        match = _BARE.match(self.text, self.pos)
        if not match:
            raise self.error(f"unexpected '{char or 'end of file'}'")
        self.pos = match.end()
        return match.group(0)

    def dictionary(self) -> dict[str, Any]:
        self.pos += 1
        out: dict[str, Any] = {}
        while True:
            self.skip()
            if self.peek() == "}":
                self.pos += 1
                return out
            if not self.peek():
                raise self.error("unclosed '{'")
            key = self.value()
            if not isinstance(key, str):
                raise self.error("a key must be a string")
            self.expect("=")
            out[key] = self.value()
            self.expect(";")

    def array(self) -> list[Any]:
        self.pos += 1
        out: list[Any] = []
        while True:
            self.skip()
            if self.peek() == ")":
                self.pos += 1
                return out
            if not self.peek():
                raise self.error("unclosed '('")
            out.append(self.value())
            self.skip()
            if self.peek() == ",":
                self.pos += 1
            elif self.peek() != ")":
                raise self.error(f"expected ',' or ')', found '{self.peek() or 'the end'}'")
