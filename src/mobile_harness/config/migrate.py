"""Upgrade config files written by older versions."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .schema import SCHEMA_VERSION

# version -> function that upgrades a config from that version to version + 1
_STEPS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {}


class MigrationError(RuntimeError):
    pass


def migrate(cfg: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Return (config at the current schema version, whether anything changed)."""
    version = int(cfg.get("schema_version", 1))
    if version > SCHEMA_VERSION:
        raise MigrationError(
            f"This config was written by a newer mobile-harness (schema {version}). "
            "Please upgrade mobile-harness."
        )
    changed = False
    while version < SCHEMA_VERSION:
        step = _STEPS.get(version)
        if step is None:
            raise MigrationError(f"No migration from schema {version}")
        cfg = step(cfg)
        version += 1
        cfg["schema_version"] = version
        changed = True
    return cfg, changed
