"""Agent evals: run golden tasks with the real agent CLIs and judge the result.

Each run copies a fixture app, sets the project up the way a person pressing Enter
through `mobile-harness setup project` would, starts the golden task and runs the team
until the change is ready for review. The user's part is scripted: the golden task's
answers to questions, and the plan approved as written. Then the hidden acceptance
checks run, and the task's metrics are read from its ledger.

Variants turn parts of the team off, so each part's worth shows in the numbers.
This spends real tokens on your accounts.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .. import __version__, config, proc
from ..config.schema import ROLES, deep_merge
from ..core import flow, metrics
from ..core.tasks import TERMINAL, State
from ..paths import ProjectPaths
from ..platforms import quiet
from ..setup.prompts import Prompter
from . import app as eval_app
from .spec import GoldenTask, Verify

DEFAULT_ANSWER = (
    "No preference. Choose the simplest option that fits the app's existing code, and "
    "write it down as an assumption."
)


@dataclass(frozen=True)
class Variant:
    name: str
    off: tuple[str, ...]
    one_provider: bool
    about: str


VARIANTS: dict[str, Variant] = {
    v.name: v
    for v in (
        Variant("team", (), False, "the whole team, as set up"),
        Variant("solo", ("planner", "qa"), True, "one agent on one provider, with the checks"),
        Variant(
            "bare",
            ("planner", "qa", "checks", "skills", "code_map"),
            True,
            "one agent on one provider and nothing else: the baseline",
        ),
        Variant("no-planner", ("planner",), False, "the team without the Planner"),
        Variant("no-qa", ("qa",), False, "the team without QA"),
        Variant("no-checks", ("checks",), False, "the team without the zero-token checks"),
        Variant("no-skills", ("skills",), False, "the team without the agent skills"),
        Variant("no-map", ("code_map",), False, "the team without the code map"),
    )
}


def verify(app: Path, check: Verify) -> tuple[str, str]:
    """One acceptance check. Returns (ok | fail | error, detail)."""
    if check.kind == "run":
        argv = list(check.run)
        if "/" in argv[0]:  # the app's own script, like ./gradlew
            script = app / argv[0]
            if os.name == "nt" and script.with_suffix(".bat").exists():
                script = script.with_suffix(".bat")
            if not script.exists():
                return "error", f"{argv[0]} is not in the app"
            argv[0] = str(script)
        elif shutil.which(argv[0]) is None:
            return "error", f"{argv[0]} is not installed"
        result = proc.run(argv, cwd=app, env=quiet.ENV, timeout=check.timeout_min * 60)
        tail = (result.stdout + result.stderr).strip()[-1500:]
        return ("ok" if result.ok else "fail"), tail
    path = app / check.file
    if check.kind == "absent":
        return ("fail", "the file exists") if path.exists() else ("ok", "")
    if check.kind == "exists":
        return ("ok", "") if path.exists() else ("fail", "the file is missing")
    if check.kind == "unchanged":
        same = eval_app.git(app, "diff", "--quiet", "HEAD", "--", check.file)
        return ("ok", "") if same.ok else ("fail", "the file was changed")
    if not path.is_file():
        return "fail", "the file is missing"
    text = path.read_text(encoding="utf-8", errors="replace")
    if check.kind == "contains":
        return ("ok", "") if check.value in text else ("fail", f"no '{check.value}'")
    if check.kind == "not_contains":
        return ("fail", f"has '{check.value}'") if check.value in text else ("ok", "")
    found = re.search(check.value, text, re.MULTILINE)
    return ("ok", "") if found else ("fail", f"no match for /{check.value}/")


def configure(app: Path, variant: Variant, provider: str, timeout_min: float) -> None:
    """Turn the variant's parts off and keep each agent run inside the task's time."""
    paths = ProjectPaths(app)
    cfg = config.load_project(paths)
    overrides: dict[str, Any] = {
        "eval": {"off": list(variant.off)},
        "limits": {"agent_timeout_min": min(30.0, timeout_min)},
        "device": {"tester": "user", "smoke_launch": False, "crash_capture": False},
    }
    if variant.one_provider:
        overrides["roles"] = {role: {"providers": [provider]} for role in ROLES}
        overrides["privacy"] = {"allowed_providers": [provider]}
    config.save_project(deep_merge(cfg, overrides), paths)


def set_up(task: GoldenTask, app: Path, how: str, log: list[str]) -> None:
    if how == "minimal":
        eval_app.write_config(task, app)
        return
    from ..setup import wizard

    quiet_prompts = Prompter(ask=lambda question: (log.append(question), "")[1], say=log.append)
    wizard.setup_project(quiet_prompts, app)


def drive(h: flow.Harness, task: GoldenTask, deadline: float, log: list[str]) -> str:
    """Play the user's part until the change is ready, blocked, or out of time."""
    unchanged = 0
    last: tuple[str, int] | None = None
    for _ in range(60):
        current = h.store.active()
        if current is None or current.state in TERMINAL:
            return "ended"
        state = current.state
        if state == State.REVIEW_READY:
            return "ready"
        if state == State.BLOCKED:
            return "blocked"
        if time.monotonic() > deadline:
            return "timeout"
        if state == State.AWAITING_ANSWERS:
            result = flow.answer(h, task.answers or DEFAULT_ANSWER)
        elif state == State.PLAN_READY:
            result = flow.approve_plan(h)
        else:
            result = flow.run_pipeline(h)
        log.append(result.message[-3000:])
        moved = h.store.active()
        mark = (str(moved.state), len(moved.history)) if moved else ("", 0)
        unchanged = unchanged + 1 if mark == last else 0
        last = mark
        if unchanged >= 2:
            return "stuck"
    return "stuck"


def run_one(
    task: GoldenTask,
    variant: Variant,
    *,
    provider: str,
    work: Path,
    setup: str = "defaults",
    base: Path | None = None,
    registry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    log: list[str] = []
    started = time.monotonic()
    out: dict[str, Any] = {
        "task": task.id,
        "platform": task.platform,
        "variant": variant.name,
        "harness": __version__,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    prepared = eval_app.prepare(task, work / "app", base=base)
    if not prepared.ok:
        return {**out, "outcome": "error", "passed": None, "error": prepared.message}
    app = prepared.app
    set_up(task, app, setup, log)
    configure(app, variant, provider, task.timeout_min)
    # Commit what setup added (AGENTS.md, MCP files...), as a person would after setup, so
    # the task starts from a clean tree and the agents' change is only theirs.
    eval_app.git(app, "add", "-A")
    eval_app.git(app, "commit", "-q", "-m", "mobile-harness setup")
    h = flow.Harness.open(app, registry=registry)
    begun = flow.start_task(h, task.title, task.request, task.type, task.size)
    if not begun.ok:
        return {**out, "outcome": "error", "passed": None, "error": begun.message}
    outcome = drive(h, task, started + task.timeout_min * 60, log)
    current = h.store.active() or h.store.get(begun.data["task"])
    if task.hidden.is_dir():
        shutil.copytree(task.hidden, app, dirs_exist_ok=True)
    checks = []
    for check in task.verify:
        status, detail = verify(app, check)
        checks.append({"about": check.about, "status": status, "detail": detail[:1500]})
    judged = all(c["status"] != "error" for c in checks)
    passed = outcome == "ready" and all(c["status"] == "ok" for c in checks)
    numbers = metrics.task_metrics(current, h.ledger.runs(current.id))
    (work / "log.txt").write_text("\n\n".join(log), encoding="utf-8")
    return {
        **out,
        "outcome": outcome,
        "passed": passed if judged else None,
        "blocked_reason": current.blocked_reason,
        "verify": checks,
        "wall_minutes": round((time.monotonic() - started) / 60, 1),
        **{k: v for k, v in numbers.items() if k not in ("task", "created_at", "ended_at")},
    }


def run(
    tasks: list[GoldenTask],
    variants: list[Variant],
    *,
    provider: str,
    repeat: int = 1,
    out_file: Path,
    setup: str = "defaults",
    keep: bool = False,
    say: Callable[[str], None] = print,
    registry: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    results = []
    top = Path(tempfile.mkdtemp(prefix="mh-eval-"))
    try:
        for task in tasks:
            if not task.verify:
                continue
            base = eval_app.prepare(task, top / task.id / "base")
            if not base.ok:
                say(f"{task.id}: skipped: {base.message}")
                continue
            shutil.rmtree(base.app / ".git", ignore_errors=True)
            for variant in variants:
                for number in range(1, repeat + 1):
                    work = top / task.id / f"{variant.name}-{number}"
                    work.mkdir(parents=True)
                    say(f"{task.id} / {variant.name} #{number}: running...")
                    result = run_one(
                        task,
                        variant,
                        provider=provider,
                        work=work,
                        setup=setup,
                        base=base.app,
                        registry=registry,
                    )
                    result["repeat"] = number
                    metrics.record(out_file, result)
                    results.append(result)
                    verdict = {True: "PASS", False: "FAIL", None: "not judged"}[result["passed"]]
                    say(
                        f"{task.id} / {variant.name} #{number}: {verdict} ({result['outcome']}, "
                        f"{result.get('tokens', 0)} tokens, {result.get('wall_minutes', 0)} min)"
                    )
    finally:
        if keep:
            say(f"Kept the app copies and logs in {top}")
        else:
            shutil.rmtree(top, ignore_errors=True)
    return results
