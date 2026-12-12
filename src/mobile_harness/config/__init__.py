"""Load, merge, validate and save mobile-harness config files."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..paths import ProjectPaths, global_config_path
from . import toml_io
from .migrate import migrate
from .schema import DEFAULT_GLOBAL, DEFAULT_PROJECT, deep_merge, validate, warnings

__all__ = [
    "load_global",
    "load_project",
    "effective",
    "save_global",
    "save_project",
    "validate",
    "warnings",
]


def _load(path: Path, defaults: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return deep_merge(defaults, {})
    raw, changed = migrate(toml_io.load(path))
    if changed:
        toml_io.dump(raw, path)
    return deep_merge(defaults, raw)


def load_global(path: Path | None = None) -> dict[str, Any]:
    return _load(path or global_config_path(), DEFAULT_GLOBAL)


def load_project(paths: ProjectPaths) -> dict[str, Any]:
    return _load(paths.config, DEFAULT_PROJECT)


def effective(global_cfg: dict[str, Any], project_cfg: dict[str, Any]) -> dict[str, Any]:
    """Project settings override global ones. Project-only sections are added as they are."""
    return deep_merge(global_cfg, project_cfg)


def save_global(cfg: dict[str, Any], path: Path | None = None) -> None:
    toml_io.dump(cfg, path or global_config_path())


def save_project(cfg: dict[str, Any], paths: ProjectPaths) -> None:
    toml_io.dump(cfg, paths.config)
