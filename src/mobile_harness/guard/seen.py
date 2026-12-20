"""When each CLI last ran the guard hook.

A hook file on disk proves nothing: Codex runs a hook only after the user trusts it, and
a CLI update can change the hook format. So the guard leaves a small stamp each time a
CLI really calls it, and `mobile-harness doctor` reads the stamp instead of guessing.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta

from ..paths import global_state_dir

REFRESH = timedelta(hours=1)  # one small write an hour at most, not one per tool call


def _path():
    return global_state_dir() / "guard-seen.json"


def _load() -> dict[str, str]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def last(cli: str) -> datetime | None:
    """When `cli` last called the guard, or None if it never did."""
    try:
        when = datetime.fromisoformat(_load().get(cli, ""))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def mark(cli: str, now: datetime | None = None) -> None:
    """Record that `cli` called the guard. Never raises: the guard's answer comes first."""
    now = now or datetime.now(UTC)
    try:
        previous = last(cli)
        if previous is not None and timedelta(0) <= now - previous < REFRESH:
            return
        data = _load()
        data[cli] = now.isoformat(timespec="seconds")
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001 - a stamp must never break or block the guard
        return


def age(when: datetime, now: datetime | None = None) -> str:
    seconds = max(0, int(((now or datetime.now(UTC)) - when).total_seconds()))
    if seconds < 3600:
        return f"{max(1, seconds // 60)} min ago"
    if seconds < 48 * 3600:
        return f"{seconds // 3600} h ago"
    return f"{seconds // 86400} days ago"
