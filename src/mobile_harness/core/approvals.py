"""One-time approvals for risky actions.

1. The guard denies a risky action and records a request: an id and the exact action.
2. The Lead asks you. You approve in your own terminal: `mobile-harness approve <id>`.
3. The guard lets that exact action through once, within the time limit.

Agents cannot approve for themselves: the guard blocks `mobile-harness approve` and any
write to the approvals folder, and the command needs an interactive terminal.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

DEFAULT_TTL_S = 15 * 60
KINDS = ("command", "edit", "read", "mcp")


def normalize(kind: str, action: str) -> str:
    action = action.strip()
    if kind == "command":
        try:
            return shlex.join(shlex.split(action, posix=True))
        except ValueError:
            return re.sub(r"\s+", " ", action)
    if kind in ("edit", "read"):
        return action.replace("\\", "/").removeprefix("./")
    return action


def digest(kind: str, action: str) -> str:
    return hashlib.sha256(f"{kind}\0{normalize(kind, action)}".encode()).hexdigest()


@dataclass
class Request:
    id: str
    kind: str
    action: str
    digest: str
    reason: str
    created_at: float
    task_id: str | None = None
    agent: str | None = None


@dataclass
class Grant:
    digest: str
    request_id: str
    kind: str
    action: str
    expires_at: float
    uses: int


class Approvals:
    def __init__(self, folder: Path, ttl_s: int = DEFAULT_TTL_S) -> None:
        self.folder = folder
        self.pending_dir = folder / "pending"
        self.granted_dir = folder / "granted"
        self.ttl_s = ttl_s

    @staticmethod
    def _write(path: Path, data: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)

    def request(
        self,
        kind: str,
        action: str,
        reason: str,
        *,
        task_id: str | None = None,
        agent: str | None = None,
    ) -> Request:
        if kind not in KINDS:
            raise ValueError(f"unknown approval kind: {kind}")
        key = digest(kind, action)
        request_id = key[:8]
        existing = self.get(request_id)
        if existing is not None:
            return existing
        req = Request(request_id, kind, action, key, reason, time.time(), task_id, agent)
        self._write(self.pending_dir / f"{request_id}.json", asdict(req))
        return req

    def get(self, request_id: str) -> Request | None:
        path = self.pending_dir / f"{request_id}.json"
        if not path.exists():
            return None
        return Request(**json.loads(path.read_text(encoding="utf-8")))

    def pending(self) -> list[Request]:
        if not self.pending_dir.is_dir():
            return []
        items = [
            Request(**json.loads(p.read_text("utf-8"))) for p in self.pending_dir.glob("*.json")
        ]
        return sorted(items, key=lambda r: r.created_at)

    def grant(self, request_id: str, *, uses: int = 1, ttl_s: int | None = None) -> Grant:
        req = self.get(request_id)
        if req is None:
            raise KeyError(f"No pending approval {request_id}.")
        grant = Grant(
            req.digest, req.id, req.kind, req.action, time.time() + (ttl_s or self.ttl_s), uses
        )
        self._write(self.granted_dir / f"{req.digest}.json", asdict(grant))
        (self.pending_dir / f"{request_id}.json").unlink(missing_ok=True)
        return grant

    def deny(self, request_id: str) -> bool:
        path = self.pending_dir / f"{request_id}.json"
        existed = path.exists()
        path.unlink(missing_ok=True)
        return existed

    def consume(self, kind: str, action: str) -> bool:
        """Use one approval for exactly this action. True if one was available."""
        path = self.granted_dir / f"{digest(kind, action)}.json"
        claimed = path.with_name(f".{path.name}.{uuid.uuid4().hex}.claim")
        try:
            os.replace(path, claimed)  # atomic: only one caller can claim it
        except FileNotFoundError:
            return False
        try:
            grant = Grant(**json.loads(claimed.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            claimed.unlink(missing_ok=True)
            return False
        if grant.expires_at < time.time():
            claimed.unlink(missing_ok=True)
            return False
        grant.uses -= 1
        if grant.uses > 0:
            self._write(path, asdict(grant))
        claimed.unlink(missing_ok=True)
        return True

    def purge_expired(self) -> int:
        removed = 0
        now = time.time()
        if self.granted_dir.is_dir():
            for path in self.granted_dir.glob("*.json"):
                try:
                    expired = json.loads(path.read_text("utf-8"))["expires_at"] < now
                except (OSError, ValueError, KeyError):
                    expired = True
                if expired:
                    path.unlink(missing_ok=True)
                    removed += 1
        for req in self.pending():
            if now - req.created_at > 24 * 3600:
                self.deny(req.id)
                removed += 1
        return removed
