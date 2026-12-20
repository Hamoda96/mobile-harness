"""Detectors read the diff between two snapshots and report risks, for zero tokens."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..architecture.profiles import chosen
from . import code, layers, migrations, stack, store, tampering
from .base import DiffContext, Finding, Severity, build_context

DETECTORS: dict[str, Callable[[DiffContext], list[Finding]]] = {
    "test-tampering": tampering.detect,
    "store-impact": store.detect,
    "data-migration": migrations.detect,
    "stack-lock": stack.detect,
    "code": code.detect,
}

__all__ = ["DETECTORS", "DiffContext", "Finding", "Severity", "build_context", "run_all"]

_ORDER = {Severity.CRITICAL: 0, Severity.WARNING: 1, Severity.INFO: 2}


def run_all(
    root: Path,
    base: str,
    head: str,
    *,
    disabled: tuple[str, ...] = (),
    cfg: dict[str, Any] | None = None,
) -> list[Finding]:
    """Every detector on the diff. `cfg` makes the architecture gate strict for the
    platforms where the user picked a profile."""
    ctx = build_context(root, base, head)
    findings: list[Finding] = []
    for name, detector in DETECTORS.items():
        if name not in disabled:
            findings.extend(detector(ctx))
    if layers.NAME not in disabled:
        findings.extend(layers.detect(ctx, chosen(cfg or {})))
    return sorted(findings, key=lambda f: (_ORDER[f.severity], f.file, f.line or 0))
