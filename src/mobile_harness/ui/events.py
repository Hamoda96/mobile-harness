"""Per-subscriber file cursors. Only poll while a stream is open."""

import json
from datetime import UTC, datetime
from pathlib import Path

from ..core.tasks import TaskStore
from ..paths import ProjectPaths
from .chat import Chat


def stamp(path: Path):
    try:
        info = path.stat()
        return path, info.st_mtime_ns, info.st_size, info.st_ino
    except FileNotFoundError:
        return path, 0, 0, 0


def tail(path: Path, offset: int = 0):
    with path.open("rb") as handle:
        handle.seek(max(offset, path.stat().st_size - 65536))
        for line in handle:
            if not line.endswith(b"\n"):
                return
            yield line.decode(errors="replace").rstrip(), handle.tell()


def json_lines(path: Path):
    if path.exists():
        for line, _ in tail(path):
            try:
                yield json.loads(line)
            except ValueError:
                continue


class Watcher:
    def __init__(self, paths: ProjectPaths, chat: Chat):
        self.paths = paths
        self.chat = chat
        self.last = {}
        self.offsets = {}

    def changed(self, key, value):
        if self.last.get(key) == value:
            return False
        self.last[key] = value
        return True

    def poll(self):
        paths = self.paths
        files = sorted(paths.tasks_active.glob("*/*"))
        if self.changed("task", [stamp(p) for p in [paths.config, *files] if p.suffix != ".log"]):
            task = TaskStore(paths).active()
            yield "task_state", {"id": task.id, "state": task.state} if task else {"state": "idle"}
        pending = sorted(map(stamp, (paths.approvals / "pending").glob("*.json")))
        if self.changed("approvals", pending):
            yield "approvals", {"count": len(pending)}
        if self.changed("spend", stamp(paths.dir / "usage.jsonl")):
            yield "spend", {"updated": self.last["spend"][1]}
        if self.changed("chat", (self.chat.busy, stamp(self.chat.file))):
            yield "chat_delta" if self.chat.busy else "chat_done", {"text": self.chat.partial}
        if self.changed("partial", self.chat.partial) and self.chat.partial:
            yield "chat_delta", {"text": self.chat.partial}
        if self.changed("board", stamp(paths.board)):
            yield "board", {"updated": str(self.last["board"][1])}
        today = datetime.now(UTC).date().isoformat()
        logs = [(paths.debug / f"{today}.jsonl", "debug_event")]
        logs.extend((p, "runner_log") for p in files if p.name == "runner.log")
        for path, kind in logs:
            _, _, size, inode = stamp(path)
            if not size:
                self.offsets.pop(path, None)
                continue
            previous, offset = self.offsets.get(path, (inode, 0))
            if previous != inode or size < offset:
                offset = 0
            if size == offset:
                continue
            for line, pos in tail(path, offset):
                self.offsets[path] = inode, pos
                try:
                    if kind == "runner_log":
                        yield kind, {"line": line}
                    elif isinstance(event := json.loads(line), dict):
                        for key in ("session", "session_id", "thread_id", "conversation_id"):
                            event.pop(key, None)
                        yield kind, event
                except ValueError:
                    continue
