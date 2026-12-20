"""Task metrics: what a task cost and how often the work came back.

One JSON line per finished task in `.mobile-harness/metrics.jsonl`, kept after the task's
files are deleted. These are the numbers the plan measures on the first real tasks:
tokens (in total and for each provider), QA failures, the user sending the work back
after it passed, and time.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from .ledger import Usage
from .tasks import State, Task


def _seconds(start: str, end: str) -> float:
    try:
        return max(
            0.0, (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
        )
    except ValueError:
        return 0.0


def _moves(task: Task, frm: str | None, to: str) -> int:
    return sum(
        1 for h in task.history if str(h.get("to")) == to and (frm is None or str(h["from"]) == frm)
    )


def task_metrics(
    task: Task, runs: list[dict[str, Any]], lead: Usage | None = None
) -> dict[str, Any]:
    """The numbers for one task, from its history and its agent runs. `lead` is what the
    Lead's own session spent meanwhile, when it can be read (Claude Code)."""
    total = Usage()
    providers: dict[str, int] = {}
    profiles: dict[str, int] = {}
    roles: dict[str, int] = {}
    agent_seconds = 0.0
    failed_runs = 0
    for run in runs:
        usage = Usage(**run.get("usage", {}))
        total = total + usage
        provider = str(run.get("provider", "?"))
        profile = str(run.get("profile") or "")
        role = str(run.get("role", "?"))
        providers[provider] = providers.get(provider, 0) + usage.billable_tokens
        prof_key = f"{provider}:{profile}" if profile else provider
        profiles[prof_key] = profiles.get(prof_key, 0) + usage.billable_tokens
        roles[role] = roles.get(role, 0) + usage.billable_tokens
        agent_seconds += float(run.get("duration_s") or 0.0)
        if run.get("status") != "ok":
            failed_runs += 1
    passed = any(str(h.get("to")) == State.REVIEW_READY for h in task.history)
    return {
        "task": task.id,
        "type": str(task.type),
        "size": str(task.size),
        "state": str(task.state),
        "created_at": task.created_at,
        "ended_at": task.updated_at,
        "minutes": round(_seconds(task.created_at, task.updated_at) / 60, 1),
        "agent_minutes": round(agent_seconds / 60, 1),
        "tokens": total.billable_tokens,
        "lead_tokens": lead.billable_tokens if lead is not None else None,
        "cache_read_tokens": total.cache_read_tokens,
        "cost_usd": round(total.cost_usd, 4) if total.cost_usd is not None else None,
        "tokens_by_provider": providers,
        "tokens_by_profile": profiles,
        "tokens_by_role": roles,
        "agent_runs": len(runs),
        "failed_runs": failed_runs,
        "question_rounds": task.counters.get("question_rounds", 0),
        "check_fails": _moves(task, State.CHECKING, State.IMPLEMENTING),
        "qa_fails": _moves(task, None, State.QA_FAILED),
        # The most telling number: the user sent the work back after it was ready.
        "rework_after_pass": sum(1 for d in task.decisions if d["what"] == "change_request"),
        "blocked": _moves(task, None, State.BLOCKED),
        "reached_review": passed,
        "verified_by": task.verified_by,
        "ablated": list(task.ablated),
    }


def record(path: Path, metrics: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(metrics, ensure_ascii=False) + "\n")


def load(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[middle])
    return (ordered[middle - 1] + ordered[middle]) / 2


def summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Totals and medians over tasks (closed and cancelled alike)."""
    by_provider: dict[str, int] = {}
    by_role: dict[str, int] = {}
    for item in items:
        for provider, tokens in item.get("tokens_by_provider", {}).items():
            by_provider[provider] = by_provider.get(provider, 0) + int(tokens)
        for role, tokens in item.get("tokens_by_role", {}).items():
            by_role[role] = by_role.get(role, 0) + int(tokens)
    return {
        "tasks": len(items),
        "closed": sum(1 for i in items if i.get("state") == State.CLOSED),
        "tokens": sum(int(i.get("tokens", 0)) for i in items),
        "lead_tokens": sum(int(i.get("lead_tokens") or 0) for i in items),
        "median_tokens": _median([float(i.get("tokens", 0)) for i in items]),
        "tokens_by_provider": by_provider,
        "tokens_by_role": by_role,
        "qa_fails": sum(int(i.get("qa_fails", 0)) for i in items),
        "check_fails": sum(int(i.get("check_fails", 0)) for i in items),
        "rework_after_pass": sum(int(i.get("rework_after_pass", 0)) for i in items),
        "median_minutes": _median([float(i.get("minutes", 0)) for i in items]),
    }


def _k(tokens: float) -> str:
    return f"{tokens / 1000:.1f}k" if tokens >= 1000 else str(int(tokens))


def text(items: list[dict[str, Any]]) -> str:
    """A table a person reads in the terminal."""
    if not items:
        return "No finished tasks yet. Numbers appear here after the first task is closed."
    lines = ["task | size | state | tokens | QA fails | check fails | sent back | minutes"]
    for i in items:
        lines.append(
            f"{i['task']} | {i['size']} | {i['state']} | {_k(i.get('tokens', 0))} | "
            f"{i.get('qa_fails', 0)} | {i.get('check_fails', 0)} | "
            f"{i.get('rework_after_pass', 0)} | {i.get('minutes', 0)}"
        )
    s = summary(items)
    providers = ", ".join(f"{p} {_k(t)}" for p, t in sorted(s["tokens_by_provider"].items()))
    roles = ", ".join(f"{r} {_k(t)}" for r, t in sorted(s["tokens_by_role"].items()))
    lines += [
        "",
        f"{s['tasks']} tasks ({s['closed']} closed): {_k(s['tokens'])} tokens "
        f"(median {_k(s['median_tokens'])} a task; {providers or 'no agent runs'}).",
    ]
    if roles:
        lines.append(f"By agent role: {roles}.")
    if s["lead_tokens"]:
        lines.append(
            f"The Lead's own Claude Code session spent {_k(s['lead_tokens'])} more while "
            "tasks were open."
        )
    lines += [
        f"QA failed {s['qa_fails']} times, checks failed {s['check_fails']} times, "
        f"the work was sent back after it was ready {s['rework_after_pass']} times. "
        f"Median time {s['median_minutes']} minutes.",
    ]
    return "\n".join(lines)
