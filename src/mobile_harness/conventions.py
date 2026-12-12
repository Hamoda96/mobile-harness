"""How the team writes commits, branches and pull requests, learned from git history.

The review pack uses this to suggest a commit message in the project's own style.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .core import snapshot

SAMPLE = 100
MOST = 0.6  # share of recent commits that must follow a style to call it the style
CONVENTIONAL = re.compile(
    r"^(feat|fix|chore|docs|refactor|test|tests|build|ci|perf|style|revert)(\(([^)]+)\))?!?: "
)
TICKET = re.compile(r"\b([A-Z][A-Z0-9]{1,9})-(\d+)\b")
TICKET_FIRST = re.compile(r"^(\[)?([A-Z][A-Z0-9]{1,9})-\d+(\])?(:)?\s")
PR_TEMPLATES = (
    ".github/pull_request_template.md",
    ".github/PULL_REQUEST_TEMPLATE.md",
    ".github/PULL_REQUEST_TEMPLATE",
    "docs/pull_request_template.md",
    "pull_request_template.md",
    "PULL_REQUEST_TEMPLATE.md",
)
# Words shaped like ticket keys that are not tickets: UTF-8, SHA-256, ISO-8601...
NOT_TICKETS = {"UTF", "SHA", "ISO", "RFC", "HTTP", "TLS", "SSL", "API", "MD", "CVE", "WCAG"}
TYPE_FOR_TASK = {"feature": "feat", "bugfix": "fix", "upgrade": "build"}
BOT_BRANCHES = ("dependabot/", "renovate/", "gh-readonly-queue/")


@dataclass
class Conventions:
    commits: int = 0  # commits looked at
    style: str = "unknown"  # conventional, ticket, free or unknown (no history)
    ticket_in_scope: bool = False  # feat(SR-12): ...
    ticket_prefix: str | None = None  # the most common ticket key prefix, like SR
    ticket_format: str = "{key} "  # how the key starts a subject: "[{key}] ", "{key}: "
    examples: list[str] = field(default_factory=list)
    branch_prefixes: list[str] = field(default_factory=list)
    pr_template: str | None = None
    commit_template: str | None = None


def _subjects(root: Path) -> list[str]:
    result = snapshot.git(root, "log", f"-n{SAMPLE}", "--no-merges", "--format=%s", check=False)
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _branches(root: Path) -> list[str]:
    result = snapshot.git(
        root,
        "for-each-ref",
        "--format=%(refname:short)",
        "refs/heads",
        "refs/remotes",
        check=False,
    )
    names = []
    for line in result.stdout.splitlines():
        name = line.strip()
        if "/" in name and name.split("/", 1)[0] in ("origin", "upstream"):
            name = name.split("/", 1)[1]
        if name and name != "HEAD":
            names.append(name)
    return names


def _ticket_prefix(subjects: list[str]) -> str | None:
    """The team's ticket key prefix: used with at least two different numbers."""
    numbers: dict[str, set[str]] = {}
    uses: Counter[str] = Counter()
    for subject in subjects:
        for match in TICKET.finditer(subject):
            prefix = match.group(1)
            if prefix in NOT_TICKETS:
                continue
            numbers.setdefault(prefix, set()).add(match.group(2))
            uses[prefix] += 1
    real = [(count, prefix) for prefix, count in uses.items() if len(numbers[prefix]) >= 2]
    return max(real)[1] if real else None


def detect(root: Path) -> Conventions:
    conv = Conventions()
    subjects = _subjects(root)
    conv.commits = len(subjects)
    if subjects:
        conventional = [CONVENTIONAL.match(s) for s in subjects]
        conventional_hits = [m for m in conventional if m]
        ticket_first = [TICKET_FIRST.match(s) for s in subjects]
        ticket_hits = [m for m in ticket_first if m and m.group(2) not in NOT_TICKETS]
        if len(conventional_hits) >= MOST * len(subjects):
            conv.style = "conventional"
            scopes = [m.group(3) for m in conventional_hits if m.group(3)]
            in_scope = [s for s in scopes if TICKET.fullmatch(s)]
            conv.ticket_in_scope = len(in_scope) >= 0.5 * len(conventional_hits)
        elif len(ticket_hits) >= MOST * len(subjects):
            conv.style = "ticket"
            formats = Counter(
                ("[{key}] " if m.group(1) and m.group(3) else "{key}: " if m.group(4) else "{key} ")
                for m in ticket_hits
            )
            conv.ticket_format = formats.most_common(1)[0][0]
        else:
            conv.style = "free"
        conv.ticket_prefix = _ticket_prefix(subjects)
        conv.examples = subjects[:3]
    prefixes = Counter(
        name.split("/", 1)[0] + "/" for name in _branches(root) if "/" in name.strip("/")
    )
    for bot in BOT_BRANCHES:
        prefixes.pop(bot, None)
    conv.branch_prefixes = [p for p, n in prefixes.most_common(5) if n >= 2]
    for candidate in PR_TEMPLATES:
        if (root / candidate).exists():
            conv.pr_template = candidate
            break
    template = snapshot.git(root, "config", "--get", "commit.template", check=False)
    conv.commit_template = template.stdout.strip() or None
    return conv


def describe(conv: Conventions) -> list[str]:
    """Lines for the understanding file."""
    if not conv.commits:
        return ["- Commits: no history yet [unsure]"]
    style = {
        "conventional": "Conventional Commits (type(scope): summary)"
        + (", with the ticket key as the scope" if conv.ticket_in_scope else ""),
        "ticket": "the ticket key first ("
        + conv.ticket_format.format(key=f"{conv.ticket_prefix or 'KEY'}-123")
        + "summary)",
        "free": "no fixed format",
    }.get(conv.style, "unknown")
    tag = "[detected]" if conv.style != "free" else "[unsure]"
    lines = [f"- Commits: {style}, from the last {conv.commits} commits {tag}"]
    if conv.examples:
        lines.append("- Recent: " + " | ".join(f'"{e[:70]}"' for e in conv.examples))
    if conv.branch_prefixes:
        lines.append(f"- Branches: {', '.join(conv.branch_prefixes)} [detected]")
    if conv.pr_template:
        lines.append(f"- Pull request template: {conv.pr_template} [detected]")
    if conv.commit_template:
        lines.append(f"- Commit template: {conv.commit_template} [detected]")
    return lines


def _lower_first(text: str) -> str:
    if len(text) > 1 and text[0].isupper() and not text[1].isupper():
        return text[0].lower() + text[1:]
    return text


def suggest_commit(conv: Conventions, *, task_type: str, title: str, request: str = "") -> str:
    """A first-line commit message in the project's style. The user can change it."""
    title = title.strip().rstrip(".")
    key = None
    if conv.ticket_prefix:
        found = re.search(rf"\b{re.escape(conv.ticket_prefix)}-\d+\b", f"{title}\n{request}")
        key = found.group(0) if found else None
    if key:
        title = re.sub(rf"^\[?{re.escape(key)}\]?:?\s*", "", title).strip() or title
    if conv.style == "conventional":
        kind = TYPE_FOR_TASK.get(task_type, "chore")
        scope = f"({key})" if key and conv.ticket_in_scope else ""
        return f"{kind}{scope}: {_lower_first(title)}"
    if conv.style == "ticket":
        ticket = key or f"{conv.ticket_prefix or 'KEY'}-<number>"
        return conv.ticket_format.format(key=ticket) + title
    return f"{key} {title}" if key else title
