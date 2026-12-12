"""Read TOML with the standard library, and write the simple TOML we produce.

The writer supports what our config files use: nested tables, strings, booleans,
integers, floats and lists of scalars. It keeps non-ASCII text (for example Arabic) as is.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any


def load(path: Path) -> dict[str, Any]:
    with path.open("rb") as handle:
        return tomllib.load(handle)


def loads(text: str) -> dict[str, Any]:
    return tomllib.loads(text)


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        if any(isinstance(item, dict | list) for item in value):
            raise TypeError("lists of tables or nested lists are not supported")
        return "[" + ", ".join(_scalar(item) for item in value) + "]"
    raise TypeError(f"unsupported TOML value type: {type(value).__name__}")


def _key(key: str) -> str:
    safe = key.replace("_", "").replace("-", "").isalnum() and key.isascii()
    return key if safe else json.dumps(key, ensure_ascii=False)


def dumps(data: dict[str, Any]) -> str:
    lines: list[str] = []

    def emit(table: dict[str, Any], prefix: list[str]) -> None:
        scalars = {k: v for k, v in table.items() if not isinstance(v, dict)}
        tables = {k: v for k, v in table.items() if isinstance(v, dict)}
        if prefix and (scalars or not tables):
            if lines:
                lines.append("")
            lines.append("[" + ".".join(_key(part) for part in prefix) + "]")
        for key, value in scalars.items():
            lines.append(f"{_key(key)} = {_scalar(value)}")
        for key, value in tables.items():
            emit(value, [*prefix, key])

    emit(data, [])
    return "\n".join(lines) + "\n"


def dump(data: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(dumps(data), encoding="utf-8")
    tmp.replace(path)
