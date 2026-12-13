"""Which provider runs a role, and what happens when one hits a limit or fails.

Provider health is kept in ~/.mobile-harness/state/providers.json, shared by all
projects, so a limit hit in one project is respected in the others.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from ..config.schema import VENDOR
from ..paths import global_state_dir
from .base import Provider
from .errors import DEFAULT_COOLDOWN, ErrorKind

FLAP_WINDOW = timedelta(minutes=5)
FLAP_COUNT = 3
FLAP_COOLDOWN = timedelta(minutes=15)


class Health:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or global_state_dir() / "providers.json"

    def _load(self) -> dict[str, Any]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def cooling_until(self, provider: str, now: datetime | None = None) -> datetime | None:
        now = now or datetime.now(UTC)
        entry = self._load().get(provider) or {}
        until = entry.get("cooldown_until")
        if not until:
            return None
        stamp = datetime.fromisoformat(until)
        return stamp if stamp > now else None

    def reason(self, provider: str) -> str | None:
        return (self._load().get(provider) or {}).get("reason")

    def mark_failure(
        self,
        provider: str,
        kind: ErrorKind,
        retry_at: datetime | None = None,
        now: datetime | None = None,
    ) -> datetime:
        now = now or datetime.now(UTC)
        data = self._load()
        entry = data.setdefault(provider, {})
        recent = [
            stamp
            for stamp in entry.get("failures", [])
            if now - datetime.fromisoformat(stamp) <= FLAP_WINDOW
        ]
        recent.append(now.isoformat())
        until = retry_at or now + DEFAULT_COOLDOWN.get(kind, timedelta(minutes=5))
        if len(recent) >= FLAP_COUNT:
            until = max(until, now + FLAP_COOLDOWN)
        entry.update(
            {"failures": recent[-10:], "cooldown_until": until.isoformat(), "reason": str(kind)}
        )
        self._save(data)
        return until

    def mark_success(self, provider: str) -> None:
        data = self._load()
        if provider in data:
            data[provider] = {}
            self._save(data)

    def clear(self, provider: str | None = None) -> None:
        data = self._load()
        if provider is None:
            data = {}
        else:
            data.pop(provider, None)
        self._save(data)


# Roles that use another role's settings (providers and models): the device tester is
# the QA agent, working on a device instead of the code.
SETTINGS_ROLE = {"tester": "qa"}


def settings_role(role: str) -> str:
    return SETTINGS_ROLE.get(role, role)


def candidates(
    role: str,
    cfg: dict[str, Any],
    registry: dict[str, Provider],
    health: Health,
    *,
    author_vendor: str | None = None,
    check_installed: bool = True,
    prefer: str | None = None,
    only: frozenset[str] | None = None,
    only_why: str = "cannot do this step",
) -> tuple[list[str], list[str]]:
    """Providers to try for `role`, in order, and plain-language notes on the ones skipped.

    `prefer` goes first if it can run. For review roles, providers from a different vendor
    than the author come first, whatever was preferred. `only`: the providers that can do
    this job; `only_why` says why the others cannot (e.g. a tool not set up for them).
    """
    allowed = cfg.get("privacy", {}).get("allowed_providers", list(registry))
    settings = cfg.get("roles", {}).get(settings_role(role), {})
    chain = list(settings.get("providers", list(registry)))
    if prefer:
        chain = [prefer, *[name for name in chain if name != prefer]]
    order: list[str] = []
    notes: list[str] = []
    for name in chain:
        if name not in registry:
            notes.append(f"{name}: unknown provider")
        elif name not in allowed:
            notes.append(f"{name}: not allowed for this project")
        elif only is not None and name not in only:
            notes.append(f"{name}: {only_why}")
        elif check_installed and registry[name].executable() is None:
            notes.append(f"{name}: not installed")
        elif (until := health.cooling_until(name)) is not None:
            local = until.astimezone().strftime("%H:%M")
            notes.append(f"{name}: resting until {local} ({health.reason(name)})")
        elif name not in order:
            order.append(name)
    if author_vendor:
        different = [name for name in order if VENDOR.get(name) != author_vendor]
        same = [name for name in order if VENDOR.get(name) == author_vendor]
        order = different + same
    return order, notes
