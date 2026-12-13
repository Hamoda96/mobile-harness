"""A device test's permission: the tester agent's taps do not ask one by one.

You approve a device test once: you asked for it, or setup turned agent testing on. For
that test, and only for its tester agent, the guard lets device and simulator tools
through until the test ends or its time runs out. Files it writes must go to the test's
evidence folder. Removing an app, wiping its data, installing anything, and anything that
reaches outside your machine still ask, which a tester agent cannot do, so they are
refused. See docs/device-testing.md.
"""

from __future__ import annotations

import json
import math
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from ..paths import PROJECT_DIRNAME

FILE = "device-session.json"
ROLE = "tester"  # the only role a device session can ever cover


@dataclass(frozen=True)
class DeviceSession:
    task: str
    until: float  # seconds since the epoch
    device: str  # as the user knows it, e.g. "Pixel 8 (emulator-5554)"
    platform: str
    why: str  # "asked" (the user asked for it) or "setting" (device.tester = agent)
    evidence: str  # the folder its screenshots and videos go to (absolute)
    role: str = ROLE
    device_id: str = ""  # the serial (Android) or UDID (iOS) the tester was given
    agent_session: str = ""  # the agent-device session the tester was told to use

    def minutes_left(self, now: float | None = None) -> int:
        """Whole minutes, rounded up: a 5-minute session shows 5 when it starts."""
        return max(0, math.ceil((self.until - (now or time.time())) / 60))


def path(root: Path) -> Path:
    return root / PROJECT_DIRNAME / FILE


def agent_session_name(task: str) -> str:
    """The agent-device session of a task's device tests: `mobile-harness-007`."""
    return f"mobile-harness-{task.split('-', 1)[0]}"


def start(
    root: Path,
    task: str,
    *,
    minutes: float,
    device: str,
    platform: str,
    why: str,
    evidence: Path,
    device_id: str = "",
    agent_session: str = "",
) -> DeviceSession:
    session = DeviceSession(
        task,
        time.time() + minutes * 60,
        device,
        platform,
        why,
        str(evidence.resolve()),
        device_id=device_id,
        agent_session=agent_session,
    )
    target = path(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(asdict(session)), encoding="utf-8")
    os.replace(temporary, target)
    return session


def current(root: Path, now: float | None = None) -> DeviceSession | None:
    """The session in force, or None: none started, ended, expired or unreadable."""
    try:
        data = json.loads(path(root).read_text(encoding="utf-8"))
        session = DeviceSession(
            task=str(data["task"]),
            until=float(data["until"]),
            device=str(data.get("device", "")),
            platform=str(data.get("platform", "")),
            why=str(data.get("why", "")),
            evidence=str(data["evidence"]),
            role=str(data.get("role", "")),
            device_id=str(data.get("device_id", "")),
            agent_session=str(data.get("agent_session", "")),
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    if session.role != ROLE or session.until <= (now or time.time()):
        return None
    if not session.evidence or not Path(session.evidence).is_absolute():
        return None
    return session


def end(root: Path) -> None:
    path(root).unlink(missing_ok=True)


def for_agent(root: Path, role: str, task: str | None) -> DeviceSession | None:
    """The session that covers this agent, or None: device tools ask as usual."""
    if role != ROLE or not task:
        return None
    session = current(root)
    return session if session is not None and session.task == task else None


def inside(value: str, folder: str) -> bool:
    """Whether a file path an agent gave is inside `folder` (relative paths never are:
    the tool may resolve them from anywhere)."""
    try:
        given = Path(os.path.expanduser(value))
        if not given.is_absolute():
            return False
        real = Path(os.path.realpath(given))
        base = Path(os.path.realpath(folder))
    except (OSError, ValueError):
        return False
    return real != base and base in real.parents
