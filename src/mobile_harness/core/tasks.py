"""Tasks and the state machine the core enforces.

Agents never move a task by themselves: the Lead asks the core, and the core checks
that the move is allowed (the right size, a passing check receipt for the current
snapshot, the round limits, and so on).
"""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import asdict, dataclass, field, fields
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from ..paths import ProjectPaths
from .locks import file_lock


class State(StrEnum):
    CREATED = "created"
    PLANNING = "planning"
    AWAITING_ANSWERS = "awaiting_answers"
    PLAN_READY = "plan_ready"
    APPROVED = "approved"
    IMPLEMENTING = "implementing"
    CHECKING = "checking"
    QA = "qa"
    QA_FAILED = "qa_failed"
    REVIEW_READY = "review_ready"
    DEVICE_TEST = "device_test"  # an agent tries the finished change on a device
    CHANGE_REQUESTED = "change_requested"
    BLOCKED = "blocked"
    CLOSED = "closed"
    CANCELLED = "cancelled"


class TaskType(StrEnum):
    FEATURE = "feature"
    BUGFIX = "bugfix"
    REVIEW = "review"  # review a diff or a pull request; no code changes
    QUESTION = "question"  # read-only answer
    UPGRADE = "upgrade"  # dependency, SDK or tool upgrade; always at least M


class Size(StrEnum):
    S = "S"
    M = "M"
    L = "L"


TERMINAL = frozenset({State.CLOSED, State.CANCELLED})

TRANSITIONS: dict[State, frozenset[State]] = {
    State.CREATED: frozenset(
        {State.PLANNING, State.IMPLEMENTING, State.QA, State.CLOSED, State.BLOCKED}
    ),
    State.PLANNING: frozenset({State.AWAITING_ANSWERS, State.PLAN_READY, State.BLOCKED}),
    State.AWAITING_ANSWERS: frozenset({State.PLANNING}),
    State.PLAN_READY: frozenset({State.APPROVED, State.PLANNING}),
    State.APPROVED: frozenset({State.IMPLEMENTING, State.BLOCKED}),
    State.IMPLEMENTING: frozenset({State.CHECKING, State.BLOCKED}),
    State.CHECKING: frozenset({State.IMPLEMENTING, State.QA, State.REVIEW_READY, State.BLOCKED}),
    State.QA: frozenset({State.REVIEW_READY, State.QA_FAILED, State.BLOCKED}),
    State.QA_FAILED: frozenset({State.IMPLEMENTING, State.BLOCKED, State.REVIEW_READY}),
    State.REVIEW_READY: frozenset(
        {State.CLOSED, State.CHANGE_REQUESTED, State.CHECKING, State.DEVICE_TEST}
    ),
    # A device test always ends back at review, whatever it found: the user decides.
    State.DEVICE_TEST: frozenset({State.REVIEW_READY}),
    State.CHANGE_REQUESTED: frozenset({State.IMPLEMENTING, State.PLANNING, State.BLOCKED}),
    State.BLOCKED: frozenset(
        {State.PLANNING, State.IMPLEMENTING, State.CHECKING, State.QA, State.REVIEW_READY}
    ),
    State.CLOSED: frozenset(),
    State.CANCELLED: frozenset(),
}

QA_OK = frozenset({"PASS", "CONCERNS", "WAIVED"})
# The parts an eval run can turn off, to measure what each one is worth.
COMPONENTS = ("planner", "qa", "checks", "skills", "code_map")
VERIFIED_BY = ("user", "agent", "both", "checks_only", "not_tested")


class TaskError(RuntimeError):
    """A move the core refuses. The message says why, in plain words."""


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass
class Limits:
    question_rounds: int = 3
    build_fix_attempts: int = 3
    qa_rounds: int = 2

    @classmethod
    def from_config(cls, cfg: dict[str, Any]) -> Limits:
        raw = cfg.get("limits", {})
        return cls(
            question_rounds=int(raw.get("question_rounds", 3)),
            build_fix_attempts=int(raw.get("build_fix_attempts", 3)),
            qa_rounds=int(raw.get("qa_rounds", 2)),
        )


@dataclass
class Task:
    id: str
    title: str
    request: str
    type: TaskType
    size: Size
    state: State = State.CREATED
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)
    base_head: str | None = None  # HEAD when the task started (None in a repo without commits)
    base_tree: str | None = None  # snapshot when the task started
    agent_tree: str | None = None  # snapshot after the implementer's last run
    agent_files: list[str] = field(default_factory=list)  # every path an agent changed
    user_files: list[str] = field(default_factory=list)  # the user's edits taken into the task
    risks: list[str] = field(default_factory=list)  # why the size was raised
    counters: dict[str, int] = field(
        default_factory=lambda: {
            "question_rounds": 0,
            "build_fix_attempts": 0,
            "qa_rounds": 0,
            "plan_version": 0,
        }
    )
    agents: dict[str, dict[str, Any]] = field(default_factory=dict)  # role -> provider, session
    models: dict[str, dict[str, Any]] = field(default_factory=dict)  # role -> chosen model
    receipts: list[dict[str, Any]] = field(default_factory=list)  # checks and QA, per tree
    decisions: list[dict[str, Any]] = field(default_factory=list)  # what the user decided
    history: list[dict[str, Any]] = field(default_factory=list)  # state changes
    blocked_from: State | None = None
    blocked_reason: str | None = None
    verified_by: str | None = None
    device_request: dict[str, Any] | None = None  # the device test asked for: why, note
    # Parts of the team turned off for an eval run (eval.off), fixed when the task starts:
    # planner, qa, checks, skills, code_map. Never set outside evals.
    ablated: list[str] = field(default_factory=list)
    # Token efficiency preset recorded when the task starts: fast | balanced | thorough.
    efficiency_mode: str = "balanced"

    # ---- serialisation -------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Task:
        known = {f.name for f in fields(cls)}
        values = {key: value for key, value in data.items() if key in known}
        values["type"] = TaskType(values["type"])
        values["size"] = Size(values["size"])
        values["state"] = State(values.get("state", State.CREATED))
        if values.get("blocked_from"):
            values["blocked_from"] = State(values["blocked_from"])
        return cls(**values)

    # ---- receipts --------------------------------------------------------------------

    def add_receipt(self, kind: str, tree: str, status: str, **details: Any) -> dict[str, Any]:
        receipt = {"kind": kind, "tree": tree, "status": status, "at": now_iso(), **details}
        self.receipts.append(receipt)
        return receipt

    def latest_receipt(self, kind: str) -> dict[str, Any] | None:
        for receipt in reversed(self.receipts):
            if receipt["kind"] == kind:
                return receipt
        return None

    def record_decision(self, what: str, **details: Any) -> None:
        self.decisions.append({"what": what, "at": now_iso(), **details})


def slugify(text: str, limit: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:limit].rstrip("-")


def _check_receipt(task: Task, kind: str, tree: str | None, ok: frozenset[str]) -> None:
    receipt = task.latest_receipt(kind)
    if receipt is None:
        raise TaskError(f"No {kind} result yet. Run the {kind} step first.")
    if tree is not None and receipt["tree"] != tree:
        raise TaskError(
            f"The {kind} result is for an older snapshot: files changed after it ran. "
            f"Run the {kind} step again."
        )
    if receipt["status"] not in ok:
        raise TaskError(f"The {kind} step did not pass ({receipt['status']}).")


def lean_review(task: Task) -> bool:
    """True when the zero-token checks alone may send the change to the user: a small
    task, or a medium one in fast mode, and only while no risk was found. A risk (a new
    permission, a migration, a dependency, a change wider than expected) always gets QA."""
    if task.risks:
        return False
    return task.size == Size.S or (task.efficiency_mode == "fast" and task.size == Size.M)


def check_transition(task: Task, target: State, limits: Limits, *, tree: str | None = None) -> None:
    """Raise TaskError if `task` may not move to `target` right now."""
    current = task.state
    if current in TERMINAL:
        raise TaskError(f"Task {task.id} is already {current}.")
    if target == State.CANCELLED:
        return
    if target not in TRANSITIONS[current]:
        raise TaskError(f"Cannot go from {current} to {target}.")
    small = task.size == Size.S

    if current == State.CREATED:
        if target == State.CLOSED and task.type != TaskType.QUESTION:
            raise TaskError("Only a question can be closed without any work.")
        if target == State.QA and task.type != TaskType.REVIEW:
            raise TaskError("Only a review task starts with QA.")
        if target == State.IMPLEMENTING and not small and "planner" not in task.ablated:
            raise TaskError(f"A size {task.size} task needs an approved plan first.")
        if task.type in (TaskType.REVIEW, TaskType.QUESTION) and target in (
            State.PLANNING,
            State.IMPLEMENTING,
        ):
            raise TaskError(f"A {task.type} task does not change code.")
    if target == State.AWAITING_ANSWERS and (
        task.counters["question_rounds"] >= limits.question_rounds
    ):
        raise TaskError(
            f"Already asked {limits.question_rounds} rounds of questions. "
            "Continue with clearly stated assumptions instead."
        )
    if target == State.APPROVED:
        _check_receipt(task, "plan_check", None, frozenset({"PASS"}))
    if target == State.DEVICE_TEST and task.type in (TaskType.REVIEW, TaskType.QUESTION):
        raise TaskError(f"A {task.type} task has no app change to try on a device.")
    fixing_build = current == State.CHECKING and target == State.IMPLEMENTING
    if fixing_build and task.counters["build_fix_attempts"] >= limits.build_fix_attempts:
        raise TaskError(
            f"{limits.build_fix_attempts} fix attempts failed. Move the task to blocked "
            "and ask the user."
        )
    no_qa = "qa" in task.ablated
    if current == State.CHECKING and target == State.REVIEW_READY and not no_qa:
        if task.risks:
            raise TaskError(f"This change hit a risk ({task.risks[-1]}), so it needs QA.")
        if not lean_review(task):
            raise TaskError(f"A size {task.size} task needs QA before review.")
    if current == State.CHECKING and target in (State.QA, State.REVIEW_READY):
        skipped = frozenset({"SKIPPED"}) if "checks" in task.ablated else frozenset()
        _check_receipt(task, "checks", tree, frozenset({"PASS"}) | skipped)
    if current == State.QA and target == State.REVIEW_READY:
        # A review-only task ends with its findings, whatever the verdict.
        allowed = QA_OK | {"FAIL"} if task.type == TaskType.REVIEW else QA_OK
        _check_receipt(task, "qa", tree, allowed)
    if current in (State.QA_FAILED, State.BLOCKED) and target == State.REVIEW_READY:
        _check_receipt(task, "qa", tree, frozenset({"WAIVED", "PASS", "CONCERNS"}))
    fixing_qa = current == State.QA_FAILED and target == State.IMPLEMENTING
    if fixing_qa and task.counters["qa_rounds"] >= limits.qa_rounds:
        raise TaskError(
            f"QA failed {limits.qa_rounds} times. Move the task to blocked and ask the user."
        )
    unverified = task.verified_by is None and task.type != TaskType.REVIEW
    if target == State.CLOSED and current == State.REVIEW_READY and unverified:
        raise TaskError("Say who tested the change on a device before closing (or 'not_tested').")
    skipping_plan = (
        current == State.BLOCKED
        and target == State.IMPLEMENTING
        and task.blocked_from in (State.CREATED, State.PLANNING)
        and not small
        and "planner" not in task.ablated
    )
    if skipping_plan:
        raise TaskError(f"A size {task.size} task needs an approved plan first.")
    rechecking = target == State.CHECKING and task.blocked_from in (State.CHECKING, State.QA)
    resuming_elsewhere = (
        current == State.BLOCKED
        and task.blocked_from is not None
        and target not in (task.blocked_from, State.PLANNING, State.IMPLEMENTING)
        and target != State.REVIEW_READY  # allowed only with a passing or waived QA (above)
        and not rechecking  # checks cost nothing and may always run again
    )
    if resuming_elsewhere:
        raise TaskError(f"Resume the task where it stopped ({task.blocked_from}).")


def apply_transition(task: Task, target: State, note: str = "") -> None:
    """Change the state and the counters. Call check_transition first."""
    previous = task.state
    if target == State.AWAITING_ANSWERS:
        task.counters["question_rounds"] += 1
    if previous == State.CHECKING and target == State.IMPLEMENTING:
        task.counters["build_fix_attempts"] += 1
    if previous == State.QA_FAILED and target == State.IMPLEMENTING:
        task.counters["qa_rounds"] += 1
    if target == State.PLAN_READY:
        task.counters["plan_version"] += 1
    if target == State.BLOCKED:
        task.blocked_from = previous
        task.blocked_reason = note or None
    elif previous == State.BLOCKED:
        task.blocked_from = None
        task.blocked_reason = None
    task.state = target
    task.updated_at = now_iso()
    task.history.append({"from": previous, "to": target, "at": task.updated_at, "note": note})


def escalate(task: Task, reason: str, to: Size = Size.M) -> bool:
    """Raise the size because of a risk. Returns True if the size changed."""
    order = [Size.S, Size.M, Size.L]
    if reason not in task.risks:
        task.risks.append(reason)
    if order.index(to) > order.index(task.size):
        task.size = to
        task.updated_at = now_iso()
        return True
    return False


def _task_order(path: Path) -> tuple[int, str]:
    number = path.parent.name.split("-", 1)[0]
    return (int(number) if number.isdigit() else 0, path.parent.name)


class TaskStore:
    """One active task per project, stored as JSON under .mobile-harness/tasks/."""

    def __init__(self, paths: ProjectPaths) -> None:
        self.paths = paths
        self.active_dir = paths.tasks_active
        self.done_dir = paths.tasks / "done"
        self.lock_path = paths.tasks / ".lock"

    # ---- reading ---------------------------------------------------------------------

    def folder(self, task: Task) -> Path:
        base = self.done_dir if task.state in TERMINAL else self.active_dir
        return base / task.id

    def _load(self, path: Path) -> Task:
        return Task.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def active(self) -> Task | None:
        if not self.active_dir.is_dir():
            return None
        found = sorted(self.active_dir.glob("*/task.json"), key=_task_order)
        return self._load(found[-1]) if found else None

    def get(self, task_id: str) -> Task:
        for base in (self.active_dir, self.done_dir):
            path = base / task_id / "task.json"
            if path.exists():
                return self._load(path)
        raise TaskError(f"No task {task_id}.")

    def require_active(self) -> Task:
        task = self.active()
        if task is None:
            raise TaskError("There is no active task. Start one with `mobile-harness task new`.")
        return task

    # ---- writing ---------------------------------------------------------------------

    def save(self, task: Task) -> None:
        folder = self.folder(task)
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / "task.json"
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(task.to_dict(), indent=2, ensure_ascii=False), "utf-8")
        os.replace(tmp, target)

    def _next_number(self) -> int:
        counter = self.paths.tasks / "counter"
        text = counter.read_text(encoding="utf-8").strip() if counter.exists() else ""
        number = int(text or 0) + 1
        counter.parent.mkdir(parents=True, exist_ok=True)
        counter.write_text(str(number), encoding="utf-8")
        return number

    def create(self, title: str, request: str, task_type: TaskType, size: Size) -> Task:
        with file_lock(self.lock_path, "task store", timeout_s=10, stale_after_s=120):
            current = self.active()
            if current is not None:
                raise TaskError(
                    f"Task {current.id} is still {current.state}. Finish or cancel it first: "
                    "one task at a time per project."
                )
            if task_type == TaskType.UPGRADE and size == Size.S:
                size = Size.M
            slug = slugify(title)
            number = self._next_number()
            task_id = f"{number:03d}-{slug}" if slug else f"{number:03d}"
            task = Task(id=task_id, title=title, request=request, type=task_type, size=size)
            self.save(task)
            (self.folder(task) / "request.md").write_text(request + "\n", encoding="utf-8")
            return task

    def move(
        self,
        task: Task,
        target: State,
        limits: Limits,
        *,
        tree: str | None = None,
        note: str = "",
    ) -> Task:
        with file_lock(self.lock_path, "task store", timeout_s=10, stale_after_s=120):
            check_transition(task, target, limits, tree=tree)
            old_folder = self.folder(task)
            apply_transition(task, target, note)
            new_folder = self.folder(task)
            if old_folder != new_folder and old_folder.exists():
                new_folder.parent.mkdir(parents=True, exist_ok=True)
                if new_folder.exists():
                    shutil.rmtree(new_folder)
                shutil.move(str(old_folder), str(new_folder))
            self.save(task)
            if target in TERMINAL:
                self._append_history(task)
            return task

    def _append_history(self, task: Task) -> None:
        line = (
            f"- {task.updated_at[:10]} `{task.id}` {task.type} {task.size} "
            f"{task.state}: {task.title}"
        )
        if task.verified_by:
            line += f" (device test: {task.verified_by})"
        if task.agent_files:
            line += f", {len(task.agent_files)} files"
        history = self.paths.history
        history.parent.mkdir(parents=True, exist_ok=True)
        with history.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def remove(self, task: Task) -> None:
        """Delete a finished task's folder (its summary stays in history.md)."""
        if task.state not in TERMINAL:
            raise TaskError("Only a finished task can be removed.")
        shutil.rmtree(self.folder(task), ignore_errors=True)

    def finished(self) -> list[Task]:
        if not self.done_dir.is_dir():
            return []
        found = sorted(self.done_dir.glob("*/task.json"), key=_task_order)
        return [self._load(path) for path in found]
