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
from . import profiles
from .base import Provider
from .errors import DEFAULT_COOLDOWN, LIMIT_ERRORS, ErrorKind

FLAP_WINDOW = timedelta(minutes=5)
FLAP_COUNT = 3
FLAP_COOLDOWN = timedelta(minutes=15)


def health_key(provider: str, profile: str = "") -> str:
    """Storage key in providers.json: bare provider for default, `provider:profile` otherwise."""
    return f"{provider}:{profile}" if profile else provider


def _one_line(text: str, limit: int = 160) -> str:
    compact = " ".join((text or "").split())
    return compact[:limit]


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

    def entries(self) -> dict[str, dict[str, Any]]:
        data = self._load()
        return {k: v for k, v in data.items() if isinstance(v, dict) and v}

    def entry(self, provider: str, *, profile: str = "") -> dict[str, Any]:
        raw = self._load().get(health_key(provider, profile))
        return raw if isinstance(raw, dict) else {}

    def cooling_until(
        self, provider: str, now: datetime | None = None, *, profile: str = ""
    ) -> datetime | None:
        now = now or datetime.now(UTC)
        until = self.entry(provider, profile=profile).get("cooldown_until")
        if not until:
            return None
        stamp = datetime.fromisoformat(until)
        return stamp if stamp > now else None

    def reason(self, provider: str, *, profile: str = "") -> str | None:
        return self.entry(provider, profile=profile).get("reason")

    def detail(self, provider: str, *, profile: str = "") -> str:
        return str(self.entry(provider, profile=profile).get("detail") or "")

    def model(self, provider: str, *, profile: str = "") -> str:
        return str(self.entry(provider, profile=profile).get("model") or "")

    def mark_failure(
        self,
        provider: str,
        kind: ErrorKind,
        retry_at: datetime | None = None,
        now: datetime | None = None,
        *,
        profile: str = "",
        detail: str = "",
        model: str | None = None,
    ) -> datetime:
        now = now or datetime.now(UTC)
        data = self._load()
        key = health_key(provider, profile)
        entry = data.setdefault(key, {})
        recent = [
            stamp
            for stamp in entry.get("failures", [])
            if now - datetime.fromisoformat(stamp) <= FLAP_WINDOW
        ]
        recent.append(now.isoformat())
        until = retry_at or now + DEFAULT_COOLDOWN.get(kind, timedelta(minutes=5))
        if len(recent) >= FLAP_COUNT:
            until = max(until, now + FLAP_COOLDOWN)
        updated: dict[str, Any] = {
            "failures": recent[-10:],
            "cooldown_until": until.isoformat(),
            "reason": str(kind),
        }
        if cleaned := _one_line(detail):
            updated["detail"] = cleaned
        if model:
            updated["model"] = model
        entry.clear()
        entry.update(updated)
        self._save(data)
        return until

    def mark_success(self, provider: str, *, profile: str = "") -> None:
        data = self._load()
        key = health_key(provider, profile)
        if key in data:
            data[key] = {}
            self._save(data)

    def clear(self, provider: str | None = None, *, profile: str = "") -> int:
        """Clear cooldown state. Returns how many entries were cleared."""
        data = self._load()
        if provider is None:
            cleared = sum(1 for v in data.values() if isinstance(v, dict) and v)
            self._save({})
            return cleared
        if profile:
            key = health_key(provider, profile)
            had = bool(data.pop(key, None))
            self._save(data)
            return 1 if had else 0
        prefix = f"{provider}:"
        keys = [k for k in data if k == provider or k.startswith(prefix)]
        cleared = sum(1 for k in keys if isinstance(data.get(k), dict) and data[k])
        for k in keys:
            data.pop(k, None)
        self._save(data)
        return cleared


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
        profile = profiles.selected_id(cfg, name)
        if name not in registry:
            notes.append(f"{name}: unknown provider")
        elif name not in allowed:
            notes.append(f"{name}: not allowed for this project")
        elif only is not None and name not in only:
            notes.append(f"{name}: {only_why}")
        elif check_installed and registry[name].executable() is None:
            notes.append(f"{name}: not installed")
        elif (until := health.cooling_until(name, profile=profile)) is not None:
            local = until.astimezone().strftime("%H:%M")
            why = health.reason(name, profile=profile) or "error"
            detail = health.detail(name, profile=profile)
            verb = "resting" if why in LIMIT_ERRORS else "paused"
            extra = f": {detail}" if detail and why not in LIMIT_ERRORS else ""
            label = f"{name} ({profile})" if profile else name
            notes.append(f"{label}: {verb} until {local} ({why}{extra})")
        elif name not in order:
            order.append(name)
    if author_vendor:
        different = [name for name in order if VENDOR.get(name) != author_vendor]
        same = [name for name in order if VENDOR.get(name) == author_vendor]
        order = different + same
    return order, notes
