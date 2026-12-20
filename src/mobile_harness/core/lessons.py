"""The learning loop: problems that keep coming back become project rules, with your OK.

Every finished task appends its problems to `problems.jsonl` (see `scenario`). This
module reads the recent tasks and looks for the same problem in two tasks or more: a
gate that failed for the same reason (`[secrets]`, `[i18n]`, `[architecture]`...), plans
that missed acceptance criteria, reviews that failed, changes you asked for after review.

For each one it suggests one short rule. Nothing is added by itself: the Lead asks you,
and `mobile-harness lessons add <key>` saves it to the project rules that every agent
reads, with the date it was added and a date to review it. A rule that is no longer
true is worse than no rule, so `mobile-harness lessons` shows the rules whose review date
passed and whether their problem came back since they were added.

Problems that a rule cannot fix (a CLI that keeps failing, a build environment, a review
by the author's own vendor) are shown as advice, never saved as rules.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

RECENT_TASKS = 20  # how far back the loop looks
MIN_TASKS = 2  # a problem in this many tasks is a pattern, not bad luck
REVIEW_AFTER = timedelta(days=90)
TAG = re.compile(r"\[([a-z][a-z0-9-]*)\]")
META = re.compile(
    r"\s*_\(lesson (?P<key>[\w-]+): seen in (?P<seen>\d+) tasks; added (?P<added>[\d-]+); "
    r"review (?P<review>[\d-]+)\)_\s*$"
)

# A gate that failed for this reason: the rule that prevents it.
GATE_RULES: dict[str, str] = {
    "secrets": "Never write keys, tokens or passwords in code; read them from local config "
    "or the CI secret store.",
    "i18n": "Put every user-facing text in the string resources, in every supported language.",
    "design-system": "Use the theme's colours and tokens, never a raw colour value.",
    "rtl": "Use start and end, never left and right, so layouts work right to left.",
    "test-tampering": "Never weaken, skip or delete a test to make it pass: fix the code, or "
    "say why the test is wrong.",
    "data-migration": "Every database schema change ships with its migration and a test for it.",
    "stack-lock": "Use the libraries the project already has; never add a second one for the "
    "same job.",
    "architecture": "Screens and ViewModels reach data only through a repository or use case; "
    "domain code never imports the UI or the platform.",
    "kmp": "Every expect declaration in common code gets an actual in each target.",
    "xcode-project": "Add every new Swift file to its Xcode target.",
    "compile": "Build the module you changed before you finish.",
    "build": "Build the module you changed before you finish.",
    "test": "Run the tests of the module you changed before you finish, and fix what fails.",
    "lint": "Run the linter on the files you changed before you finish.",
    "style": "Run the project's formatter on the files you changed before you finish.",
}
# A kind of problem: the rule that prevents it.
KIND_RULES: dict[str, tuple[str, str]] = {
    "plan_gaps": (
        "plans",
        "Give every acceptance criterion a step that does it and the evidence that proves it.",
    ),
    "review_failed": (
        "reviews",
        "Before you finish, check the change against every acceptance criterion in the plan.",
    ),
    "change_requested": (
        "intent",
        "When the request leaves a screen, a text or a behaviour open, ask before planning.",
    ),
}
ADVICE_KINDS = {
    "build_environment": "The build failed outside the code in {n} tasks. Run "
    "`mobile-harness doctor` and fix the build setup.",
    "same_vendor_review": "In {n} tasks no other vendor could review. Allow a second CLI "
    "(`privacy.allowed_providers`) so QA is independent.",
}


@dataclass
class Suggestion:
    key: str
    rule: str  # "" for advice
    tasks: list[str]
    count: int  # problems, across those tasks
    advice: str = ""

    def line(self) -> str:
        what = self.rule or self.advice
        return f"{what} (seen in {len(self.tasks)} tasks: {', '.join(self.tasks[-5:])})"


@dataclass
class Saved:
    key: str
    rule: str
    seen: int
    added: str
    review: str
    since: int = 0  # tasks finished after it was added
    back_in: list[str] = field(default_factory=list)  # of those, where the problem came back

    def due(self, today: date) -> bool:
        try:
            return date.fromisoformat(self.review) <= today
        except ValueError:
            return False


def _recent(items: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    ends = [str(i.get("task")) for i in items if i.get("kind") == "task_end"]
    keep = set(ends[-limit:])
    return [i for i in items if str(i.get("task")) in keep and i.get("kind") != "task_end"]


def keys_of(item: dict[str, Any]) -> list[str]:
    """What a problem says about which rule would have prevented it."""
    kind = str(item.get("kind"))
    if kind == "checks_failed":
        return sorted(set(TAG.findall(str(item.get("detail") or ""))) & set(GATE_RULES))
    if kind in KIND_RULES:
        return [KIND_RULES[kind][0]]
    if kind in ADVICE_KINDS:
        return [kind]
    if kind == "agent_run_failed" and item.get("provider"):
        return [f"cli-{item['provider']}"]
    return []


def _rule_for(key: str) -> str:
    if key in GATE_RULES:
        return GATE_RULES[key]
    for name, rule in KIND_RULES.values():
        if name == key:
            return rule
    return ""


def suggest(
    items: list[dict[str, Any]],
    rules_text: str = "",
    *,
    recent: int = RECENT_TASKS,
    min_tasks: int = MIN_TASKS,
) -> list[Suggestion]:
    """Problems seen in `min_tasks` of the recent tasks that no saved rule covers yet.
    Rules first, most tasks first; then advice."""
    tasks: dict[str, list[str]] = defaultdict(list)
    count: Counter[str] = Counter()
    for item in _recent(items, recent):
        for key in keys_of(item):
            task = str(item.get("task"))
            if task not in tasks[key]:
                tasks[key].append(task)
            count[key] += 1
    have = {s.key for s in saved(rules_text)}
    found = []
    offered: set[str] = set()
    for key, ids in sorted(tasks.items(), key=lambda kv: -len(kv[1])):
        if len(ids) < min_tasks or key in have:
            continue
        rule = _rule_for(key)
        if rule and (rule in rules_text or rule in offered):
            continue
        offered.add(rule)
        if rule:
            found.append(Suggestion(key, rule, ids, count[key]))
        elif key in ADVICE_KINDS:
            found.append(Suggestion(key, "", ids, count[key], ADVICE_KINDS[key].format(n=len(ids))))
        elif key.startswith("cli-") and count[key] >= 3:
            cli = key.removeprefix("cli-")
            advice = (
                f"{cli} failed {count[key]} times in {len(ids)} tasks. Check "
                f"`mobile-harness doctor`, or move {cli} down in `roles.<role>.providers`."
            )
            found.append(Suggestion(key, "", ids, count[key], advice))
    return sorted(found, key=lambda s: (not s.rule, -len(s.tasks), s.key))


def saved(rules_text: str) -> list[Saved]:
    """The lessons already in the project rules, with their dates."""
    out = []
    for line in rules_text.splitlines():
        match = META.search(line)
        if match and line.startswith("- "):
            rule = line[2 : match.start()].strip()
            out.append(
                Saved(match["key"], rule, int(match["seen"]), match["added"], match["review"])
            )
    return out


def rule_line(suggestion: Suggestion, today: date) -> str:
    review = today + REVIEW_AFTER
    return (
        f"{suggestion.rule} _(lesson {suggestion.key}: seen in {len(suggestion.tasks)} tasks; "
        f"added {today.isoformat()}; review {review.isoformat()})_"
    )


def kept(rules_text: str, key: str, today: date) -> str | None:
    """The rules with lesson `key`'s review date moved on. None when it is not there."""
    lines = rules_text.splitlines()
    for index, line in enumerate(lines):
        match = META.search(line)
        if match and match["key"] == key:
            review = (today + REVIEW_AFTER).isoformat()
            start, end = match.span("review")
            lines[index] = line[:start] + review + line[end:]
            return "\n".join(lines) + "\n"
    return None


def with_effect(lessons: list[Saved], items: list[dict[str, Any]]) -> list[Saved]:
    """For each saved lesson: tasks finished since it was added, and where it came back."""
    ends = [i for i in items if i.get("kind") == "task_end"]
    for lesson in lessons:
        after = {str(i.get("task")) for i in ends if str(i.get("at", ""))[:10] > lesson.added}
        lesson.since = len(after)
        lesson.back_in = sorted(
            {
                str(i.get("task"))
                for i in items
                if str(i.get("task")) in after and lesson.key in keys_of(i)
            }
        )
    return lessons


def report(items: list[dict[str, Any]], rules_text: str, today: date) -> str:
    """`mobile-harness lessons`: suggestions, advice, and the saved lessons with their effect."""
    found = suggest(items, rules_text)
    lessons = with_effect(saved(rules_text), items)
    lines: list[str] = []
    rules = [s for s in found if s.rule]
    advice = [s for s in found if not s.rule]
    if rules:
        lines.append(
            "Suggested rules (ask the user; save one with `mobile-harness lessons add <key>`):"
        )
        lines += [f"- {s.key}: {s.line()}" for s in rules]
    if advice:
        lines += ["", "Advice (not a rule for the agents):"] if lines else ["Advice:"]
        lines += [f"- {s.line()}" for s in advice]
    if lessons:
        lines += ["", "Saved lessons:"] if lines else ["Saved lessons:"]
        for lesson in lessons:
            effect = (
                f"came back in {', '.join(lesson.back_in)}"
                if lesson.back_in
                else "has not come back"
            )
            due = " REVIEW DUE" if lesson.due(today) else ""
            lines.append(
                f"- {lesson.key}: added {lesson.added}, {lesson.since} tasks since, {effect}; "
                f"review {lesson.review}.{due}"
            )
        if any(lesson.due(today) for lesson in lessons):
            lines.append(
                "Ask the user whether each due rule is still true: keep it with "
                "`mobile-harness lessons keep <key>`, or remove its line from the project rules."
            )
    if not lines:
        ended = sum(1 for i in items if i.get("kind") == "task_end")
        return (
            f"No pattern yet in the last {min(ended, RECENT_TASKS)} finished tasks: no problem "
            f"came back in {MIN_TASKS} tasks."
        )
    return "\n".join(lines)


def close_note(items: list[dict[str, Any]], rules_text: str) -> str:
    """One line for the Lead when a task closes and a new rule is ready, else ''."""
    rules = [s for s in suggest(items, rules_text) if s.rule]
    if not rules:
        return ""
    top = rules[0]
    return (
        f"\nA problem keeps coming back ({top.key}, in {len(top.tasks)} tasks). Suggest this "
        f'rule to the user: "{top.rule}" If they agree: `mobile-harness lessons add {top.key}`.'
    )
