"""Serialize only what the workspace needs. All decisions go through the existing core."""

import hashlib
import re
from dataclasses import asdict
from pathlib import Path

from .. import conventions, tickets
from ..core import approvals, board, evidence, flow, report, snapshot
from ..core.ledger import Usage
from ..core.tasks import State, TaskStore, TaskType
from ..guard.globs import matches
from ..paths import ProjectPaths
from ..providers import profiles
from ..providers.fallback import candidates, settings_role
from ..providers.runner import model_for
from .events import json_lines

ACTIVE = {
    "planning": "planner",
    "approved": "implementer",
    "implementing": "implementer",
    "change_requested": "implementer",
    "checking": "gates",
    "qa": "qa",
    "device_test": "tester",
}


def summary(entry, busy):
    paths = ProjectPaths(Path(entry["path"]))
    status = "Idle"
    try:
        task = TaskStore(paths).active()
        if any((paths.approvals / "pending").glob("*.json")) or (
            task and task.state in ("awaiting_answers", "plan_ready", "blocked")
        ):
            status = "Needs you"
        elif busy or (task and flow.runner_alive(flow.Harness.open(paths.root), task)):
            status = "Working"
        elif task and task.state == "review_ready":
            status = "Review ready"
    except (OSError, ValueError, RuntimeError):
        status = "Unavailable"
    return {**entry, "status": status, "configured": paths.config.exists()}


def roles(h, task, runs, busy, working):
    names = ["lead", "planner", "implementer", "gates", "qa"]
    if h.cfg["device"]["tester"] in ("agent", "both") or (
        task
        and (task.device_request or task.state == "device_test" or task.latest_receipt("device"))
    ):
        names.append("tester")
    allowed = h.cfg.get("privacy", {}).get("allowed_providers", list(h.registry))
    for role in names:
        active = bool(task and working and ACTIVE.get(task.state) == role)
        provider = ""
        chosen: dict = {}
        if role == "lead":
            provider = h.cfg["lead"]["provider"]
            active = busy
        elif role != "gates":
            chosen = task.models.get(settings_role(role), {}) if task else {}
            chain = [
                p
                for p in h.cfg.get("roles", {}).get(settings_role(role), {}).get("providers", [])
                if p in allowed
            ]
            order, _ = candidates(role, h.cfg, h.registry, h.health, check_installed=False)
            fallback = order[0] if order else ""
            provider = chosen.get("provider") or (chain[0] if chain else fallback)
        profile = profiles.selected_id(h.cfg, provider) if provider else ""
        model = (
            chosen.get("model") or model_for(h.cfg, provider, role, str(task.size) if task else "M")
            if provider
            else None
        )
        yield dict(role=role, provider=provider, profile=profile, model=model, active=active)


def spend(h, task):
    runs = h.ledger.runs(task.id if task else None)
    items = []
    for run in runs:
        usage = Usage(**run.get("usage", {}))
        items.append(
            {
                **{
                    k: run.get(k)
                    for k in ("role", "provider", "profile", "model", "duration_s", "status", "at")
                },
                "units": usage.billable_tokens,
                "cached": usage.cache_read_tokens,
                "cost": usage.cost_usd,
            }
        )
    history = [
        dict(
            task=m["task"],
            state=m["state"],
            minutes=m.get("minutes"),
            units=m.get("tokens"),
            cost=m.get("cost_usd"),
        )
        for m in json_lines(h.paths.metrics)
    ]
    return dict(runs=items, breakdown=report.spend_breakdown(runs), history=history[-30:])


def photos(h, task):
    folder = h.folder(task) / "evidence"
    if not folder.resolve().is_relative_to(h.paths.tasks_active.resolve()) or folder.is_symlink():
        return {}
    return {
        p.name: p
        for p in folder.glob("*")
        if p.is_file()
        and not p.is_symlink()
        and p.stat().st_size <= evidence.MAX_IMAGE
        and evidence.kind_of(p) == "screenshot"
    }


def revision(h, task):
    """Bind a decision to the displayed state and plan, even within one second."""
    digest = hashlib.sha256()
    for name in ("task.json", "plan.json", f"questions-{task.counters['question_rounds']}.json"):
        path = h.folder(task) / name
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()


def _implementer_runs(h, task) -> list[dict]:
    folder = h.folder(task)
    if not folder.exists():
        return []
    items = []
    for path in sorted(folder.glob("implementer-*.json")):
        data = h.load_json(task, path.name)
        if isinstance(data, dict):
            items.append(
                dict(
                    status=str(data.get("status") or ""),
                    summary=str(data.get("summary") or data.get("text") or ""),
                    files_changed=list(data.get("files_changed") or []),
                    tests_added=list(data.get("tests_added") or []),
                    could_not=list(data.get("could_not") or []),
                    notes=list(data.get("notes") or []),
                )
            )
    return items


def _handoffs(task, plan, impl_runs, checks, qa, device) -> list[dict]:
    """Chronological team handoffs and results for the live office chat (zero tokens)."""
    events: list[dict] = []
    for entry in task.history:
        to = str(entry.get("to") or "")
        at = str(entry.get("at") or "")
        note = str(entry.get("note") or "")
        if to == "planning":
            events.append(
                dict(
                    frm="lead",
                    to="planner",
                    role="planner",
                    title="Lead → Planner",
                    body=note or f"Picked up task: {task.title}",
                    at=at,
                )
            )
        elif to == "awaiting_answers":
            events.append(
                dict(
                    frm="planner",
                    to="lead",
                    role="planner",
                    title="Planner → Lead",
                    body="Has clarifying questions before drafting the plan.",
                    at=at,
                )
            )
        elif to == "plan_ready":
            steps = len((plan or {}).get("steps") or [])
            events.append(
                dict(
                    frm="planner",
                    to="lead",
                    role="planner",
                    title="Planner → Lead",
                    body=f"Plan ready ({steps} steps) — waiting for your approval.",
                    at=at,
                )
            )
        elif to == "implementing":
            events.append(
                dict(
                    frm="lead",
                    to="implementer",
                    role="implementer",
                    title="Lead → Implementer",
                    body=(
                        "Fixing reported issues."
                        if note == "fixing"
                        else "Started implementing the changes."
                    ),
                    at=at,
                )
            )
        elif to == "checking":
            latest = impl_runs[-1] if impl_runs else None
            summary = (latest or {}).get("summary") or f"Updated {len(task.agent_files)} file(s)."
            events.append(
                dict(
                    frm="implementer",
                    to="gates",
                    role="implementer",
                    title="Implementer → Quality gates",
                    body=summary,
                    at=at,
                )
            )
        elif to == "qa":
            events.append(
                dict(
                    frm="gates",
                    to="qa",
                    role="qa",
                    title="Quality gates → QA reviewer",
                    body="Checks passed (0 tokens). Handed diff to QA reviewer.",
                    at=at,
                )
            )
        elif to == "qa_failed":
            summary = (qa or {}).get("summary") or "QA requested fixes."
            events.append(
                dict(
                    frm="qa",
                    to="implementer",
                    role="qa",
                    title="QA reviewer → Implementer",
                    body=summary,
                    at=at,
                )
            )
        elif to == "device_test":
            events.append(
                dict(
                    frm="lead",
                    to="tester",
                    role="tester",
                    title="Lead → Device tester",
                    body="Running app verification on device.",
                    at=at,
                )
            )
        elif to == "review_ready":
            if qa:
                qa_note = qa.get("summary") or "Ready for your review."
                body = f"QA {qa.get('verdict', 'PASS')}: {qa_note}"
                frm, role = "qa", "qa"
            elif device:
                dev_note = device.get("summary") or "Finished."
                body = f"Device test {device.get('status', '')}: {dev_note}"
                frm, role = "tester", "tester"
            elif checks:
                body = f"Checks {checks.get('status', 'PASS')} (0 tokens) — ready for your review."
                frm, role = "gates", "gates"
            else:
                body = "Ready for your review."
                frm, role = "implementer", "implementer"
            events.append(
                dict(
                    frm=frm,
                    to="lead",
                    role=role,
                    title=f"{frm.capitalize()} → Lead",
                    body=body,
                    at=at,
                )
            )
    return events


def state(h, chat):
    task = h.store.active()
    spending = spend(h, task)
    working = bool(task and flow.runner_alive(h, task))
    data = dict(
        task=None,
        spend=spending,
        working=working,
        roles=list(roles(h, task, spending["runs"], chat.busy, working)),
        approvals=[asdict(r) for r in approvals.Approvals(h.paths.approvals).pending()],
        messages=chat.history()["messages"],
        busy=chat.busy,
        partial=chat.partial,
    )
    if task:
        version = revision(h, task)
        info = {
            k: getattr(task, k)
            for k in (
                "id",
                "title",
                "request",
                "state",
                "size",
                "type",
                "agent_files",
                "user_files",
                "blocked_reason",
                "verified_by",
                "counters",
                "updated_at",
            )
        }
        questions = h.load_json(task, f"questions-{task.counters['question_rounds']}.json") or {}
        plan = h.load_json(task, "plan.json")
        qa = h.load_json(task, "qa.json")
        checks = task.latest_receipt("checks")
        device = h.load_json(task, "device-test.json")
        impl_runs = _implementer_runs(h, task)
        info.update(
            revision=version,
            questions=questions.get("questions", []),
            plan=plan,
            qa=qa,
            findings=h.load_json(task, "findings.json") or [],
            checks=checks,
            device=device,
            evidence=list(photos(h, task)),
            implementer_runs=impl_runs,
            timeline=_handoffs(task, plan, impl_runs, checks, qa, device),
            commit="",
        )
        if task.state == State.REVIEW_READY and task.agent_files:
            info["commit"] = conventions.suggest_commit(
                conventions.detect(h.root),
                task_type=str(task.type),
                title=task.title,
                request=task.request,
            )
        data["task"] = info
    return data


def board_state(h):
    data = board.Board(h.paths).read()
    return {
        "cards": data["cards"],
        "source": data.get("source") or {},
        "trackers": tickets.found(h.root, h.cfg),
    }


def board_change(h, data):
    cards = board.Board(h.paths)
    kind = data["action"]
    if kind == "add":
        return cards.add(
            data["title"],
            notes=data.get("notes", ""),
            column=data.get("column", "todo"),
            kind=data.get("type", "task"),
        )
    if kind == "edit":
        return cards.edit(
            data["id"], title=data.get("title"), notes=data.get("notes"), kind=data.get("type")
        )
    if kind == "move":
        cards.move([data["id"]], data["column"], before=data.get("before", ""))
        return {}
    if kind == "remove":
        cards.remove([data["id"]])
        return {}
    if kind == "source":
        cards.remember_source(data["tool"], data.get("project", ""), data.get("scope", ""))
        return {}
    raise ValueError("Unknown board change.")


def diff(h):
    task = h.store.require_active()
    old = task.base_tree or snapshot.EMPTY_TREE
    current = snapshot.write_tree(h.root)
    changes = snapshot.changed_files(h.root, old, current)
    paths = [
        f":(literal){c.path}" for c in changes if not matches(c.path, h.cfg["paths"]["secrets"])
    ]
    patch = snapshot.diff(h.root, old, current, *paths) if paths else ""
    patch = re.sub(r"(?ms)^GIT binary patch\n.*?(?=^diff --git |\Z)", "Binary file\n", patch)
    return {
        "patch": patch[:500000],
        "truncated": len(patch) > 500000,
        "hidden": len(changes) - len(paths),
        "outside": [c.path for c in snapshot.changed_files(h.root, task.agent_tree, current)]
        if task.agent_tree
        else [],
    }


def guard(h, data):
    queue = approvals.Approvals(h.paths.approvals)
    key = data["id"]
    if not re.fullmatch("[0-9a-f]{8}", key):
        raise ValueError("Invalid approval.")
    req = queue.get(key)
    if (
        not req
        or req.id != key
        or req.digest != approvals.digest(req.kind, req.action)
        or req.digest != data["digest"]
        or req.created_at != data["created_at"]
    ):
        raise ValueError("This request changed. Refresh first.")
    if data["action"] == "allow":
        queue.grant(key)
    elif data["action"] == "deny":
        queue.deny(key)
    else:
        raise ValueError("Unknown decision.")
    return {"message": "Decision saved."}


def action(h, data, owned):
    task = h.store.active()
    kind = data["action"]
    if kind == "push" and not task:
        if not data.get("head") or snapshot.head(h.root) != data["head"]:
            raise ValueError("The commit changed. Check the branch before pushing.")
        return result(flow.push(h))
    if not task or task.id != data["id"] or revision(h, task) != data["revision"]:
        raise ValueError("The task changed. Refresh before deciding.")
    if kind not in ("rollback", "cancel") and flow.runner_alive(h, task):
        raise ValueError("Wait for the current run to finish.")
    text = data.get("text", "").strip()
    if kind in ("answer", "revise", "waive", "change") and not text:
        raise ValueError("Enter your response first.")
    if kind == "change" and task.state != State.REVIEW_READY:
        raise ValueError("Wait until review.")
    if kind == "close" and task.state == State.REVIEW_READY:
        if text and flow.outside_edits(h, task):
            raise ValueError("Include your edits and rerun checks before committing.")
        if task.verified_by is None and task.type != TaskType.REVIEW:
            flow.tested(h, "not_tested")
    actions = {
        "approve": flow.approve_plan,
        "answer": lambda h: flow.answer(h, text),
        "revise": lambda h: flow.revise_plan(h, text),
        "retry": flow.retry,
        "include-edits": flow.include_edits,
        "waive": lambda h: flow.waive(h, data["item"], text),
        "tested": lambda h: flow.tested(h, data["by"]),
        "close": lambda h: flow.close(
            h,
            commit_message=text or None,
            on_my_responsibility=bool(data.get("confirm_commit")),
        ),
        "push": flow.push,
        "change": lambda h: flow.request_change(h, text),
        "rollback": flow.rollback,
        "cancel": flow.cancel,
        "run": flow.start_background,
    }
    step = actions[kind](h)
    if (
        step.ok
        and kind in ("answer", "approve", "revise", "retry", "include-edits", "change")
        and (step.state != State.BLOCKED)
    ):
        step = flow.start_background(h)
    if (
        step.ok
        and kind in ("run", "answer", "approve", "revise", "retry", "include-edits", "change")
        and (info := flow._runner_info(h, task))
    ):
        owned[h.root] = (h, task, info["pid"])
    response = result(step)
    if kind == "close" and text:
        response["head"] = snapshot.head(h.root)
    return response


def result(step):
    if not step.ok:
        raise ValueError(step.message)
    return {"message": step.message}
