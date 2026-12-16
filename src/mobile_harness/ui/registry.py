"""The machine's project list. Deleting an entry never deletes files."""

import hashlib
import json
import os
import threading
import uuid
from pathlib import Path

from .. import config
from ..core import snapshot
from ..core.locks import file_lock
from ..core.tasks import now_iso
from ..paths import ProjectPaths, find_project_root, global_home
from ..platforms.detect import detect


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    with tmp.open("x", encoding="utf-8") as handle:
        os.chmod(tmp, 0o600)
        json.dump(data, handle, ensure_ascii=False)
    tmp.replace(path)


class Registry:
    def __init__(self, start: Path | None = None):
        self.file = global_home() / "projects.json"
        self.lock = threading.RLock()
        self.file.parent.mkdir(parents=True, exist_ok=True)
        if root := find_project_root(start):
            self.add(root)

    def read(self) -> dict:
        return json.loads(self.file.read_text("utf-8")) if self.file.exists() else {}

    def add(self, path: Path, name: str = "") -> dict:
        root = path.expanduser().resolve()
        if find_project_root(root) != root or not snapshot.is_git_repo(root):
            raise ValueError("Choose the root folder of a Git project.")
        paths = ProjectPaths(root)
        if paths.dir.is_symlink():
            raise ValueError("The project state directory cannot be a link.")
        key = hashlib.sha256(os.fsencode(root)).hexdigest()[:20]
        platforms = config.load_project(paths)["project"]["platforms"]
        with self.lock, file_lock(self.file.with_suffix(".lock"), "register project"):
            data = self.read()
            old = data.get(key, {})
            data[key] = dict(
                id=key,
                name=name.strip() or old.get("name") or root.name,
                path=str(root),
                lastOpened=now_iso(),
                platforms=platforms or old.get("platforms") or detect(root).platforms,
            )
            write_json(self.file, data)
            return data[key]

    def root(self, key: str) -> Path:
        path = Path(self.read()[key]["path"])
        if find_project_root(path) != path or ProjectPaths(path).dir.is_symlink():
            raise ValueError("Project unavailable. Check its folder.")
        return path

    def remove(self, key: str):
        with self.lock, file_lock(self.file.with_suffix(".lock"), "forget project"):
            data = self.read()
            del data[key]
            write_json(self.file, data)
