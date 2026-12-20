"""What happened in a task, told as a story, and what went wrong in it, as data.

Both are built from what the task already keeps (its state changes, decisions, receipts,
saved answers and the ledger), with no tokens and no extra bookkeeping in the flow. When
a task ends, the harness writes:

- `.mobile-harness/scenarios/<task>.md`: the scenario, readable from top to bottom: what
  you asked, the questions and answers, the plan, who worked on it with which model, every
  check and review, each round of rework, what it cost, and a one-line outcome;
- `.mobile-harness/problems.jsonl`: one line per problem (a failed check, a failed review,
  a change you asked for after review, a stop, a failed agent run...), so problems can be
  counted across tasks and the harness improved where it really fails;
- `.mobile-harness/PROBLEMS.md`: a short summary of that file, rewritten each time.

Both outlive the task folder, which is deleted after a push. Secrets are masked.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..redact import redact
from .ledger import Usage
from .report import model_choice
from .tasks import State, Task

# What a problem says about where the fix belongs.
CATEGORIES = {
    "agent": "an agent's work did not pass a check or review",
    "intent": "the team missed what you wanted",
    "plan": "the plan needed changes",
    "provider": "a CLI or model failed, hit a limit or answered badly",
    "environment": "the build or the device failed for a reason outside the code",
    "harness": "mobile-harness itself failed or stopped the team",
    "process": "a safeguard was weaker than intended",
    "accepted": "you accepted a risk or a failed review",
}
DONE_FIRST_TIME = "done first time"
DONE_WITH_REWORK = "done after rework"
STOPPED = "stopped"
IN_PROGRESS = "in progress"
MAX_ITEMS = 8  # problems or findings listed per step, so a scenario stays readable


@dataclass
class Outcome:
    label: str  # done first time | done after rework | stopped | in progress
    why: str

    def line(self) -> str:
        return f"{self.label}: {self.why}" if self.why else self.label


# ---- reading what the task kept ----------------------------------------------------------------


def _json(folder: Path, name: str) -> Any:
    path = folder / name
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    except (OSError, ValueError):
        return None


def _text(folder: Path, name: str) -> str:
    path = folder / name
    try:
        return path.read_text(encoding="utf-8").strip() if path.exists() else ""
    except OSError:
        return ""


def _numbered(folder: Path, prefix: str) -> list[dict[str, Any]]:
    """`qa-1.json`, `qa-2.json`... in order."""
    found = []
    for path in folder.glob(f"{prefix}-*.json"):
        suffix = path.stem[len(prefix) + 1 :]
        if suffix.isdigit() and isinstance(data := _json(folder, path.name), dict):
            found.append((int(suffix), data))
    return [data for _, data in sorted(found, key=lambda item: item[0])]


def _receipts(task: Task, kind: str) -> list[dict[str, Any]]:
    return [r for r in task.receipts if r.get("kind") == kind]


def _decisions(task: Task, what: str) -> list[dict[str, Any]]:
    return [d for d in task.decisions if d.get("what") == what]


def _blocks(task: Task) -> list[dict[str, Any]]:
    return [h for h in task.history if str(h.get("to")) == State.BLOCKED]


def _time(stamp: str) -> str:
    """'2026-12-20T11:42:03+00:00' -> '11:42' (the date is in the header)."""
    return stamp[11:16] if len(stamp) >= 16 else stamp


def _one_line(text: Any, limit: int = 300) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def _usage(runs: list[dict[str, Any]]) -> Usage:
    total = Usage()
    for run in runs:
        total = total + Usage(**run.get("usage", {}))
    return total


def _agent_of(task: Task, role: str) -> tuple[str, str]:
    """(provider, model) a role last ran on in this task."""
    agent = task.agents.get(role) or {}
    chosen = task.models.get(role) or {}
    provider = str(agent.get("provider") or chosen.get("provider") or "")
    model = str(chosen.get("model") or "") if chosen.get("provider") == provider else ""
    return provider, model


# ---- the outcome -------------------------------------------------------------------------------


def rework(task: Task) -> dict[str, int]:
    """How often the work went back: failed checks, failed reviews, your change requests."""
    return {
        "check fixes": sum(1 for r in _receipts(task, "checks") if r.get("status") == "FAIL"),
        "failed reviews": sum(1 for r in _receipts(task, "qa") if r.get("status") == "FAIL"),
        "change requests": len(_decisions(task, "change_request")),
        "stops": len(_blocks(task)),
    }


def outcome(task: Task) -> Outcome:
    counts = {name: n for name, n in rework(task).items() if n}
    if task.state == State.CANCELLED:
        last_stop = _blocks(task)[-1].get("note") if _blocks(task) else ""
        return Outcome(STOPPED, _one_line(last_stop or "cancelled", 200))
    if task.state != State.CLOSED:
        return Outcome(IN_PROGRESS, str(task.state))
    if not counts:
        return Outcome(DONE_FIRST_TIME, "")
    return Outcome(DONE_WITH_REWORK, ", ".join(f"{n} {name}" for name, n in counts.items()))


# ---- problems ----------------------------------------------------------------------------------


def _stop_category(note: str) -> str:
    text = note.lower()
    if "unexpected error" in text:
        return "harness"
    if "outside the code" in text or "doctor" in text:
        return "environment"
    if any(word in text for word in ("limit", "provider", "quota", "rest", "could not run")):
        return "provider"
    if "files changed outside the team" in text:
        return "intent"
    if "budget" in text:
        return "process"
    return "agent"


def problems(task: Task, folder: Path, runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every problem in the task, one dict each, oldest first."""
    items: list[dict[str, Any]] = []

    def add(at: str, kind: str, category: str, role: str, detail: str, **extra: Any) -> None:
        provider, model = _agent_of(task, role) if role else ("", "")
        items.append(
            {
                "task": task.id,
                "type": str(task.type),
                "size": str(task.size),
                "at": at,
                "kind": kind,
                "category": category,
                "role": role,
                "provider": extra.pop("provider", None) or provider,
                "model": extra.pop("model", None) or model,
                "detail": redact(_one_line(detail)),
                **extra,
            }
        )

    for receipt in _receipts(task, "plan_check"):
        if receipt.get("status") == "FAIL":
            gaps = receipt.get("problems") or []
            add(receipt["at"], "plan_gaps", "plan", "planner", "; ".join(gaps[:MAX_ITEMS]))
    for decision in _decisions(task, "revise_plan"):
        add(decision["at"], "plan_revised", "plan", "planner", decision.get("text", ""))
    for receipt in _receipts(task, "checks"):
        status = receipt.get("status")
        if status in ("FAIL", "ENVIRONMENT"):
            found = receipt.get("problems") or []
            add(
                receipt["at"],
                "checks_failed" if status == "FAIL" else "build_environment",
                "agent" if status == "FAIL" else "environment",
                "implementer",
                "; ".join(found[:MAX_ITEMS]) or status,
                count=len(found),
            )
    reviews = _numbered(folder, "qa")
    qa_receipts = _receipts(task, "qa")
    # Older tasks numbered their QA files by failed round; pair files only when they line up.
    paired = len(reviews) == len([r for r in qa_receipts if r.get("status") != "WAIVED"])
    index = -1
    for receipt in qa_receipts:
        status = receipt.get("status")
        index += status != "WAIVED"  # a waiver has no review file of its own
        data = reviews[index] if paired and status != "WAIVED" else {}
        if status == "FAIL":
            findings = [
                f"[{f.get('severity')}] {f.get('file')}: {f.get('problem')}"
                for f in data.get("findings", [])
            ]
            add(
                receipt["at"],
                "review_failed",
                "agent",
                "implementer",
                "; ".join(findings[:MAX_ITEMS]) or data.get("summary", ""),
                reviewer=receipt.get("provider", ""),
            )
        if receipt.get("same_vendor"):
            add(
                receipt["at"],
                "same_vendor_review",
                "process",
                "qa",
                "no other vendor could review, so the author's vendor reviewed its own work",
                provider=receipt.get("provider", ""),
            )
        if status == "WAIVED":
            add(receipt["at"], "review_waived", "accepted", "", receipt.get("reason", ""))
    for receipt in _receipts(task, "device"):
        if receipt.get("status") == "FAIL":
            add(receipt["at"], "device_test_failed", "agent", "implementer", "device test failed")
    for decision in _decisions(task, "change_request"):
        add(decision["at"], "change_requested", "intent", "", decision.get("text", ""))
    for decision in _decisions(task, "waive"):
        item = decision.get("item", "")
        add(decision["at"], "finding_waived", "accepted", "", f"{item}: {decision.get('reason')}")
    for stop in _blocks(task):
        note = str(stop.get("note") or "")
        add(stop["at"], "stopped", _stop_category(note), "", note or "stopped")
    for run in runs:
        if run.get("status") not in (None, "ok"):
            add(
                str(run.get("at", "")),
                "agent_run_failed",
                "provider",
                str(run.get("role") or ""),
                f"{run.get('status')} after {round(float(run.get('duration_s') or 0))} s",
                provider=str(run.get("provider") or ""),
                model=str(run.get("model") or ""),
            )
    return sorted(items, key=lambda item: item["at"])


# ---- the scenario ------------------------------------------------------------------------------


def _plan_lines(plan: dict[str, Any]) -> list[str]:
    lines = []
    for step in plan.get("steps", [])[:20]:
        files = ", ".join(step.get("files", [])[:4])
        lines.append(f"{step.get('n', '-')}. {_one_line(step.get('text'), 200)}")
        if files:
            lines[-1] += f" ({files})"
    accepted = [
        f"- AC{a.get('id')}. {_one_line(a.get('text'), 200)} (evidence: {a.get('evidence')})"
        for a in plan.get("acceptance", [])
    ]
    if accepted:
        lines += ["", "Acceptance criteria:", *accepted]
    return lines


def _team_lines(task: Task, runs: list[dict[str, Any]]) -> list[str]:
    if not runs:
        return ["No agent ran."]
    lines = [
        "| Time | Role | CLI | Model | Result | Tokens | Minutes |",
        "|---|---|---|---|---|---|---|",
    ]
    for run in runs:
        usage = Usage(**run.get("usage", {}))
        lines.append(
            f"| {_time(str(run.get('at', '')))} | {run.get('role')} | {run.get('provider')} "
            f"| {run.get('model') or 'CLI default'} | {run.get('status')} "
            f"| {usage.billable_tokens:,} | {float(run.get('duration_s') or 0) / 60:.1f} |"
        )
    choices = [
        f"- {model_choice(d)}, chosen by {d.get('by') or 'lead'}: {_one_line(d.get('reason'), 200)}"
        for d in task.decisions
        if d["what"] == "model" and d.get("provider")
    ]
    if choices:
        lines += ["", "Models chosen for this task:", *choices]
    return lines


def _timeline(task: Task, folder: Path) -> list[str]:
    events: list[tuple[str, str]] = []
    for move in task.history:
        note = f" ({_one_line(move.get('note'), 160)})" if move.get("note") else ""
        events.append((move["at"], f"{move.get('from')} → {move.get('to')}{note}"))
    for receipt in task.receipts:
        kind, status = receipt.get("kind"), receipt.get("status")
        text = f"{kind}: {status}"
        if kind == "checks" and receipt.get("problems") and status != "PASS":
            text += f", {len(receipt['problems'])} problem(s)"
        if kind == "qa" and receipt.get("provider"):
            text += f" (reviewed by {receipt['provider']})"
        events.append((receipt["at"], text))
    for decision in task.decisions:
        what = decision.get("what", "")
        details = {k: v for k, v in decision.items() if k not in ("what", "at")}
        shown = ", ".join(f"{k}={_one_line(v, 80)}" for k, v in details.items())
        events.append((decision["at"], f"decision: {what}" + (f" ({shown})" if shown else "")))
    return [f"- {_time(at)} {text}" for at, text in sorted(events, key=lambda e: e[0])]


def _qa_lines(folder: Path, task: Task) -> list[str]:
    lines = []
    receipts = [r for r in _receipts(task, "qa") if r.get("status") != "WAIVED"]
    reviews = _numbered(folder, "qa")
    paired = len(reviews) == len(receipts)
    for index, data in enumerate(reviews):
        verdict = receipts[index].get("status") if paired else data.get("verdict")
        lines.append(f"Round {index + 1}: {verdict}. {_one_line(data.get('summary'), 300)}")
        for finding in data.get("findings", [])[:MAX_ITEMS]:
            lines.append(
                f"- [{finding.get('severity')}] {finding.get('file')}: "
                f"{_one_line(finding.get('problem'), 200)}"
            )
    return lines


def _check_lines(task: Task) -> list[str]:
    lines = []
    for number, receipt in enumerate(_receipts(task, "checks"), start=1):
        lines.append(f"Run {number}: {receipt.get('status')}")
        for problem in (receipt.get("problems") or [])[:MAX_ITEMS]:
            lines.append(f"- {_one_line(problem, 200)}")
    return lines


def render(task: Task, folder: Path, runs: list[dict[str, Any]], lead: Usage | None = None) -> str:
    """The scenario of one task, as Markdown."""
    result = outcome(task)
    total = _usage(runs)
    out = [
        f"# {task.id}: {task.title}",
        "",
        f"- Outcome: **{result.line()}**",
        f"- {task.type}, size {task.size}, mode {task.efficiency_mode}",
        f"- Started {task.created_at[:16].replace('T', ' ')}, "
        f"last change {task.updated_at[:16].replace('T', ' ')} (UTC)",
        f"- Spend: {total.billable_tokens:,} tokens in {len(runs)} agent run(s)"
        + (f", ${total.cost_usd:.2f}" if total.cost_usd else "")
        + (
            f"; the Lead's Claude Code session: {lead.billable_tokens:,} tokens"
            if lead is not None and lead.billable_tokens
            else ""
        ),
    ]
    if task.verified_by:
        out.append(f"- Tested on a device by: {task.verified_by}")
    if task.risks:
        out.append(f"- Risks found: {'; '.join(_one_line(r, 160) for r in task.risks)}")
    sections: list[tuple[str, list[str]]] = [("What you asked", [_text(folder, "request.md")])]
    questions = [q for data in _numbered(folder, "questions") for q in data.get("questions", [])]
    answers = _text(folder, "answers.md")
    if questions or answers:
        asked = [f"- {_one_line(q, 300)}" for q in questions]
        sections.append(("Questions and answers", [*asked, "", answers] if answers else asked))
    if isinstance(plan := _json(folder, "plan.json"), dict):
        approved = _decisions(task, "plan_approved")
        head = [f"Approved at {_time(approved[-1]['at'])}.", ""] if approved else []
        sections.append(
            (f"Plan (version {task.counters.get('plan_version', 1)})", head + _plan_lines(plan))
        )
    sections.append(("Who worked on it", _team_lines(task, runs)))
    if check_lines := _check_lines(task):
        sections.append(("Checks (zero tokens)", check_lines))
    if qa_lines := _qa_lines(folder, task):
        sections.append(("Review", qa_lines))
    if found := problems(task, folder, runs):
        sections.append(
            (
                "Problems",
                [f"- {_time(p['at'])} [{p['category']}] {p['kind']}: {p['detail']}" for p in found],
            )
        )
    sections.append(("Timeline", _timeline(task, folder)))
    for title, body in sections:
        out += ["", f"## {title}", "", *body]
    return redact("\n".join(out).rstrip() + "\n")


# ---- writing and reading the files -------------------------------------------------------------


def scenarios_dir(project_dir: Path) -> Path:
    return project_dir / "scenarios"


def problems_file(project_dir: Path) -> Path:
    return project_dir / "problems.jsonl"


def record(
    project_dir: Path,
    task: Task,
    folder: Path,
    runs: list[dict[str, Any]],
    lead: Usage | None = None,
) -> None:
    """Write the finished task's scenario and append its problems."""
    target = scenarios_dir(project_dir)
    target.mkdir(parents=True, exist_ok=True)
    (target / f"{task.id}.md").write_text(render(task, folder, runs, lead), encoding="utf-8")
    found = problems(task, folder, runs)
    result = outcome(task)
    summary_line = {
        "task": task.id,
        "at": task.updated_at,
        "kind": "task_end",
        "category": "",
        "outcome": result.label,
        "why": result.why,
        "type": str(task.type),
        "size": str(task.size),
        "tokens": _usage(runs).billable_tokens,
        "lead_tokens": lead.billable_tokens if lead is not None else None,
    }
    with problems_file(project_dir).open("a", encoding="utf-8") as handle:
        for item in [*found, summary_line]:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    (project_dir / "PROBLEMS.md").write_text(
        summary_text(load_problems(project_dir)), encoding="utf-8"
    )


def load_problems(project_dir: Path) -> list[dict[str, Any]]:
    path = problems_file(project_dir)
    if not path.exists():
        return []
    items = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            items.append(item)
    return items


def listed(project_dir: Path) -> list[dict[str, Any]]:
    """One entry per finished task with its outcome, newest first."""
    ends = [i for i in load_problems(project_dir) if i.get("kind") == "task_end"]
    return list(reversed(ends))


def summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    ends = [i for i in items if i.get("kind") == "task_end"]
    found = [i for i in items if i.get("kind") != "task_end"]
    outcomes = Counter(str(i.get("outcome")) for i in ends)
    who = Counter(
        f"{i.get('role')} on {i.get('provider')}"
        for i in found
        if i.get("role") and i.get("provider")
    )
    return {
        "tasks": len(ends),
        "outcomes": dict(outcomes),
        "problems": len(found),
        "by_category": dict(Counter(str(i.get("category")) for i in found).most_common()),
        "by_kind": dict(Counter(str(i.get("kind")) for i in found).most_common()),
        "by_agent": dict(who.most_common()),
    }


def summary_text(items: list[dict[str, Any]], recent: int = 15) -> str:
    data = summary(items)
    if not data["tasks"] and not data["problems"]:
        return "# Problems\n\nNo finished tasks yet.\n"
    first = data["outcomes"].get(DONE_FIRST_TIME, 0)
    lines = [
        "# Problems",
        "",
        f"{data['tasks']} finished task(s): {first} done first time, "
        f"{data['outcomes'].get(DONE_WITH_REWORK, 0)} after rework, "
        f"{data['outcomes'].get(STOPPED, 0)} stopped. {data['problems']} problem(s) recorded.",
    ]
    if data["by_category"]:
        lines += ["", "## Where the fix belongs", ""]
        lines += [
            f"- {name}: {count} ({CATEGORIES.get(name, name)})"
            for name, count in data["by_category"].items()
        ]
    if data["by_kind"]:
        lines += ["", "## What happened", ""]
        lines += [f"- {name}: {count}" for name, count in data["by_kind"].items()]
    if data["by_agent"]:
        lines += ["", "## Whose work came back", ""]
        lines += [f"- {name}: {count}" for name, count in data["by_agent"].items()]
    found = [i for i in items if i.get("kind") != "task_end"][-recent:]
    if found:
        lines += ["", f"## Latest {len(found)}", ""]
        lines += [
            f"- {str(i.get('at'))[:10]} `{i.get('task')}` [{i.get('category')}] "
            f"{i.get('kind')}: {i.get('detail')}"
            for i in reversed(found)
        ]
    return "\n".join(lines) + "\n"
