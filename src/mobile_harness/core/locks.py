"""Simple cross-platform lock files (one build at a time, one agent per device...)."""

from __future__ import annotations

import json
import os
import socket
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


class LockBusy(RuntimeError):
    def __init__(self, path: Path, holder: dict[str, Any]) -> None:
        self.path = path
        self.holder = holder
        what = holder.get("purpose") or "another job"
        super().__init__(f"Busy: {what} (pid {holder.get('pid')}, since {holder.get('since')})")


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)  # signal 0 only checks; never use this on Windows
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return not _zombie(pid)


def _zombie(pid: int) -> bool:
    """A finished process its parent has not collected yet (Linux only; elsewhere False)."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat.rsplit(")", 1)[-1].split()[:1] == ["Z"]


def read_holder(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _is_stale(holder: dict[str, Any], stale_after_s: float | None) -> bool:
    if holder.get("host") == socket.gethostname() and not pid_alive(int(holder.get("pid", 0))):
        return True
    if stale_after_s is not None:
        try:
            since = datetime.fromisoformat(holder["since"])
        except (KeyError, TypeError, ValueError):
            return True
        if since.tzinfo is None:
            since = since.replace(tzinfo=UTC)
        return (datetime.now(UTC) - since).total_seconds() > stale_after_s
    return False


def try_acquire(path: Path, purpose: str, stale_after_s: float | None = None) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            if _is_stale(read_holder(path), stale_after_s):
                path.unlink(missing_ok=True)
                continue
            return False
        holder = {
            "pid": os.getpid(),
            "host": socket.gethostname(),
            "purpose": purpose,
            "since": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(holder, handle)
        return True
    return False


def release(path: Path) -> None:
    holder = read_holder(path)
    if holder.get("pid") in (None, os.getpid()):
        path.unlink(missing_ok=True)


@contextmanager
def file_lock(
    path: Path,
    purpose: str,
    *,
    timeout_s: float = 0.0,
    stale_after_s: float | None = None,
    poll_s: float = 0.5,
) -> Iterator[None]:
    """Hold `path` as a lock. Waits up to `timeout_s`, then raises LockBusy."""
    deadline = time.monotonic() + timeout_s
    while not try_acquire(path, purpose, stale_after_s):
        if time.monotonic() >= deadline:
            raise LockBusy(path, read_holder(path))
        time.sleep(poll_s)
    try:
        yield
    finally:
        release(path)
