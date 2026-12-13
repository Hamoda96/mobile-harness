"""Golden tasks: a request on a small fixture app, with checks that say whether it was done.

evals/
  fixtures/<fixture>/          a small app, one per platform
  tasks/<id>/task.toml         the request and how to judge it
  tasks/<id>/hidden/           files copied into the app after the team finished
                               (acceptance tests the agents never saw)
  tasks/<id>/defects/*.patch   known bad changes the zero-token checks must catch
  tasks/<id>/solution.patch    a good change the checks must pass
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.tasks import Size, TaskType

VERIFY_KINDS = ("contains", "not_contains", "matches", "absent", "exists", "unchanged", "run")


class SpecError(ValueError):
    """A golden task file is wrong; the message says where."""


@dataclass
class Verify:
    about: str
    kind: str
    file: str = ""
    value: str = ""
    run: list[str] = field(default_factory=list)
    timeout_min: float = 20


@dataclass
class Defect:
    patch: Path
    expect: str
    about: str
    # fail: the checks must fail with a problem that says `expect`.
    # flag: a finding that says it must be shown in the review pack (warnings never block).
    level: str = "fail"


@dataclass
class GoldenTask:
    id: str
    folder: Path
    fixture: Path
    platform: str
    type: TaskType
    size: Size
    title: str
    request: str
    answers: str = ""
    prepare: list[list[str]] = field(default_factory=list)
    locales: list[str] = field(default_factory=lambda: ["en"])
    timeout_min: float = 60
    verify: list[Verify] = field(default_factory=list)
    defects: list[Defect] = field(default_factory=list)
    solution: Path | None = None

    @property
    def hidden(self) -> Path:
        return self.folder / "hidden"


def _verify(index: int, raw: dict[str, Any], where: str) -> Verify:
    about = str(raw.get("about") or f"check {index + 1}")
    if "run" in raw:
        argv = raw["run"]
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
            raise SpecError(f"{where}: verify.run must be a list of strings")
        return Verify(about, "run", run=argv, timeout_min=float(raw.get("timeout_min", 20)))
    file = raw.get("file")
    if not isinstance(file, str) or not file or file.startswith(("/", "..")):
        raise SpecError(f"{where}: verify '{about}' needs a relative file")
    for kind in ("contains", "not_contains", "matches"):
        if kind in raw:
            return Verify(about, kind, file=file, value=str(raw[kind]))
    for kind in ("absent", "exists", "unchanged"):
        if raw.get(kind) is True:
            return Verify(about, kind, file=file)
    raise SpecError(f"{where}: verify '{about}' needs one of {', '.join(VERIFY_KINDS)}")


def load(path: Path, root: Path) -> GoldenTask:
    """Read one task.toml; `root` is the evals folder (it holds fixtures/)."""
    where = str(path)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise SpecError(f"{where}: {exc}") from exc
    folder = path.parent
    for key in ("fixture", "platform", "title", "request"):
        if not isinstance(raw.get(key), str) or not raw[key].strip():
            raise SpecError(f"{where}: '{key}' is missing")
    fixture = root / "fixtures" / raw["fixture"]
    if not fixture.is_dir():
        raise SpecError(f"{where}: fixture '{raw['fixture']}' is not in {root / 'fixtures'}")
    try:
        task_type = TaskType(raw.get("type", "feature"))
        size = Size(raw.get("size", "M"))
    except ValueError as exc:
        raise SpecError(f"{where}: {exc}") from exc
    prepare = raw.get("prepare", [])
    if not isinstance(prepare, list) or not all(
        isinstance(c, list) and c and all(isinstance(a, str) for a in c) for c in prepare
    ):
        raise SpecError(f"{where}: prepare must be a list of commands (lists of strings)")
    defects = []
    for item in raw.get("defect", []):
        patch = folder / str(item.get("patch", ""))
        if not patch.is_file():
            raise SpecError(f"{where}: defect patch {patch.name or '(none)'} is missing")
        if not str(item.get("expect", "")).strip():
            raise SpecError(f"{where}: defect {patch.name} needs 'expect' (text in the problem)")
        level = str(item.get("level", "fail"))
        if level not in ("fail", "flag"):
            raise SpecError(f"{where}: defect {patch.name}: level must be fail or flag")
        about = str(item.get("about") or patch.stem)
        defects.append(Defect(patch, str(item["expect"]), about, level))
    solution = folder / "solution.patch"
    verify = [_verify(i, v, where) for i, v in enumerate(raw.get("verify", []))]
    if not verify and not defects:
        raise SpecError(f"{where}: a golden task needs verify checks or defects")
    return GoldenTask(
        id=str(raw.get("id") or folder.name),
        folder=folder,
        fixture=fixture,
        platform=raw["platform"],
        type=task_type,
        size=size,
        title=raw["title"].strip(),
        request=raw["request"].strip(),
        answers=str(raw.get("answers", "")).strip(),
        prepare=prepare,
        locales=list(raw.get("locales", ["en"])),
        timeout_min=float(raw.get("timeout_min", 60)),
        verify=verify,
        defects=defects,
        solution=solution if solution.is_file() else None,
    )


def find_root(start: Path, given: str | None = None) -> Path:
    """The evals folder: --dir, else ./evals, else the folder itself if it has tasks/."""
    if given:
        root = Path(given).expanduser().resolve()
    elif (start / "evals" / "tasks").is_dir():
        root = start / "evals"
    else:
        root = start
    if not (root / "tasks").is_dir():
        raise SpecError(
            f"No golden tasks in {root}. Run this from a clone of the mobile-harness "
            "repository, or pass --dir <its evals folder>."
        )
    return root


def load_all(root: Path, only: list[str] | None = None) -> list[GoldenTask]:
    tasks = [load(path, root) for path in sorted((root / "tasks").glob("*/task.toml"))]
    if only:
        wanted = set(only)
        missing = wanted - {t.id for t in tasks}
        if missing:
            raise SpecError(f"No golden task named {', '.join(sorted(missing))}")
        tasks = [t for t in tasks if t.id in wanted]
    return tasks
