"""Gate evals: do the zero-token checks catch known bad changes? No agents, no tokens.

Each defect patch is applied as if an agent wrote it, then the task's check step runs,
exactly as in a real task. A defect is caught when the checks fail and one of the
problems says what the golden task expects. The good solution must pass.
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..core import flow, snapshot
from ..core.tasks import Size, State, TaskType
from . import app as eval_app
from .spec import GoldenTask

CAUGHT, MISSED, PASSED, FAILED, SKIPPED = "caught", "missed", "passed", "failed", "skipped"


@dataclass
class GateResult:
    task: str
    case: str  # a defect's patch name, or "solution"
    about: str
    outcome: str  # caught | missed (defects), passed | failed (solution), skipped
    detail: str = ""
    level: str = "fail"  # fail: must fail the checks; flag: must be shown as a finding

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Checked:
    status: str  # PASS | FAIL | ENVIRONMENT
    problems: str  # what failed the checks
    findings: str  # every finding, warnings too (shown in the review pack)


def check_patch(task: GoldenTask, base: Path, work: Path, patch: Path) -> Checked:
    """Apply one patch to a fresh copy and run the task's check step on it."""
    copy = eval_app.prepare(task, work, base=base)
    if not copy.ok:
        return Checked("ENVIRONMENT", copy.message, "")
    eval_app.write_config(task, work)
    h = flow.Harness.open(work)
    started = flow.start_task(h, f"gate {patch.stem}", task.request, TaskType.FEATURE, Size.S)
    if not started.ok:
        return Checked("ENVIRONMENT", started.message, "")
    current = h.store.require_active()
    h.move(current, State.IMPLEMENTING, note="eval: patch applied as the agent's change")
    applied = eval_app.git(work, "apply", "--whitespace=nowarn", str(patch.resolve()))
    if not applied.ok:
        return Checked("ENVIRONMENT", f"the patch does not apply: {applied.stderr.strip()}", "")
    tree = snapshot.write_tree(work)
    current.agent_files = [
        c.path for c in snapshot.changed_files(work, current.base_tree or snapshot.EMPTY_TREE, tree)
    ]
    current.agent_tree = tree
    h.move(current, State.CHECKING)
    result = flow.check_step(h)
    problems = "\n".join(result.data.get("problems", [])) or result.message
    findings = "\n".join(
        f"[{f['detector']}] {f['file']}: {f['message']}"
        for f in h.load_json(h.store.require_active(), "findings.json") or []
    )
    return Checked(str(result.state), problems, findings)


def run(
    tasks: list[GoldenTask],
    *,
    keep: bool = False,
    say: Callable[[str], None] = print,
) -> list[GateResult]:
    results: list[GateResult] = []
    top = Path(tempfile.mkdtemp(prefix="mh-gates-"))
    try:
        for task in tasks:
            cases = [(d.patch, d.about, d.expect, d.level) for d in task.defects]
            if task.solution is not None:
                cases.append((task.solution, "the good change", "", "fail"))
            if not cases:
                continue
            base = eval_app.prepare(task, top / task.id / "base")
            if not base.ok:
                for patch, about, _, _ in cases:
                    results.append(GateResult(task.id, patch.stem, about, SKIPPED, base.message))
                say(f"{task.id}: skipped ({base.message.splitlines()[-1] if base.log else ''})")
                continue
            # The base copy keeps its packages; each case gets its own copy of it.
            shutil.rmtree(base.app / ".git", ignore_errors=True)
            # The good change first: a warning it shows too does not tell a defect apart.
            cases.sort(key=lambda case: case[0] != task.solution)
            good_findings = ""
            for number, (patch, about, expect, level) in enumerate(cases, start=1):
                work = top / task.id / f"case-{number}"
                checked = check_patch(task, base.app, work, patch)
                solution = patch == task.solution
                wanted = expect.lower()
                if solution:
                    good_findings = checked.findings.lower()
                if checked.status == "ENVIRONMENT":
                    outcome = SKIPPED
                elif solution:
                    outcome = PASSED if checked.status == "PASS" else FAILED
                elif level == "flag" and wanted in checked.findings.lower():
                    outcome = MISSED if wanted in good_findings else CAUGHT
                elif checked.status == "FAIL" and wanted in checked.problems.lower():
                    outcome = CAUGHT
                else:
                    outcome = MISSED
                name = "solution" if solution else patch.stem
                detail = checked.problems if checked.status != "PASS" else checked.findings
                result = GateResult(task.id, name, about, outcome, detail[:2000], level)
                results.append(result)
                say(f"{task.id} / {name}: {outcome}")
                if not keep:
                    shutil.rmtree(work, ignore_errors=True)
    finally:
        if keep:
            say(f"Kept the app copies in {top}")
        else:
            shutil.rmtree(top, ignore_errors=True)
    return results


def summary(results: list[GateResult]) -> str:
    defects = [r for r in results if r.case != "solution"]
    caught = sum(1 for r in defects if r.outcome == CAUGHT)
    judged = sum(1 for r in defects if r.outcome != SKIPPED)
    solutions = [r for r in results if r.case == "solution" and r.outcome != SKIPPED]
    passed = sum(1 for r in solutions if r.outcome == PASSED)
    skipped = sum(1 for r in results if r.outcome == SKIPPED)
    lines = [
        f"The checks caught {caught} of {judged} known bad changes, and passed "
        f"{passed} of {len(solutions)} good ones."
    ]
    if skipped:
        lines.append(
            f"{skipped} skipped: the checks could not run here (a missing tool, or no network)."
        )
    for r in results:
        if r.outcome in (MISSED, FAILED):
            lines.append(f"- {r.task} / {r.case} ({r.about}): {r.outcome}")
    return "\n".join(lines)
