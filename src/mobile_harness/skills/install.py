"""Install, update and remove catalog skills with the skills CLI (`npx skills`).

The CLI is pinned, telemetry is off, each skill comes from its reviewed commit, and the
files it writes must hash to the reviewed value, or the skill is removed again.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .. import proc
from ..core import snapshot
from .catalog import Skill
from .lock import CLAUDE_DIR, LOCK, SKILLS_DIR, read_lock, skill_hash
from .scan import Review, review

CLI = "skills@1.10.1"
NODE_MIN = (22, 20)
# Telemetry off. This also turns off the skills.sh audit requests: the reviewed pin, the
# hash and the local review stand in for them.
ENV = {"DISABLE_TELEMETRY": "1", "DO_NOT_TRACK": "1"}
AGENT_IDS = {"claude": "claude-code", "codex": "codex", "agy": "antigravity-cli"}
TIMEOUT_S = 300.0

Runner = Callable[..., proc.Result]


def node_problem(runner: Runner = proc.run) -> str | None:
    """Why skills cannot be installed on this computer, or None."""
    if shutil.which("npx") is None:
        return "Node.js is not installed (the skills installer needs Node 22.20 or newer)"
    out = runner(["node", "--version"], timeout=30)
    match = re.match(r"v(\d+)\.(\d+)", out.stdout.strip())
    if not match:
        return "the Node.js version could not be read (the skills installer needs 22.20+)"
    if (int(match[1]), int(match[2])) < NODE_MIN:
        return f"Node.js {out.stdout.strip()} is too old (the skills installer needs 22.20+)"
    return None


def agent_ids(providers: list[str]) -> list[str]:
    return [AGENT_IDS[p] for p in providers if p in AGENT_IDS] or ["codex"]


def add_argv(skills: list[Skill], agents: list[str]) -> list[str]:
    """One `skills add` for skills of the same source, at its reviewed commit."""
    source = skills[0].source
    argv = [shutil.which("npx") or "npx", "-y", CLI, "add", f"{source.repo}@{source.commit}"]
    for skill in skills:
        argv += ["--skill", skill.name]
    for agent in agents:
        argv += ["-a", agent]
    return [*argv, "-y", "--no-gitignore"]


def remove_argv(names: list[str]) -> list[str]:
    return [shutil.which("npx") or "npx", "-y", CLI, "remove", *names, "--agent", "*", "-y"]


def shared(root: Path) -> bool:
    """The team tracks skills-lock.json in git: installs change the team's files."""
    return snapshot.git(root, "ls-files", "--error-unmatch", LOCK, check=False).ok


def keep_local(root: Path, names: list[str]) -> None:
    """Hide the installed files from git on this computer only (.git/info/exclude)."""
    snapshot.ensure_excluded(root, f"/{LOCK}")
    for name in names:
        snapshot.ensure_excluded(root, f"/{SKILLS_DIR.as_posix()}/{name}/")
        snapshot.ensure_excluded(root, f"/{CLAUDE_DIR.as_posix()}/{name}")


@dataclass
class Outcome:
    installed: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)  # name -> why
    reviews: dict[str, Review] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.failed


def _by_source(skills: list[Skill]) -> list[list[Skill]]:
    groups: dict[str, list[Skill]] = {}
    for skill in skills:
        groups.setdefault(skill.source.repo, []).append(skill)
    return list(groups.values())


def verify(root: Path, skill: Skill) -> str | None:
    """Why an installed catalog skill is not the reviewed one, or None."""
    entry = read_lock(root).get(skill.name)
    folder = root / SKILLS_DIR / skill.name
    if entry is None or not folder.is_dir():
        return "the installer did not install it"
    if entry.get("commit") != skill.source.commit:
        return f"it came from commit {str(entry.get('commit'))[:12]}, not the reviewed one"
    found = skill_hash(folder)
    if found != skill.hash or entry.get("computedHash") != skill.hash:
        return "its files differ from the reviewed version"
    return None


def add(
    root: Path,
    skills: list[Skill],
    providers: list[str],
    *,
    runner: Runner = proc.run,
) -> Outcome:
    """Install catalog skills for these providers' CLIs, then check each one."""
    outcome = Outcome()
    agents = agent_ids(providers)
    local = not shared(root)
    for group in _by_source(skills):
        result = runner(add_argv(group, agents), cwd=root, env=ENV, timeout=TIMEOUT_S)
        for skill in group:
            problem = verify(root, skill)
            if problem is None:
                found = review(root / SKILLS_DIR / skill.name)
                outcome.reviews[skill.name] = found
                if not found.ok:
                    problem = "the review found: " + "; ".join(found.blocking[:3])
            if problem is None:
                outcome.installed.append(skill.name)
                continue
            if not result.ok:
                tail = (result.stderr or result.stdout).strip().splitlines()[-3:]
                problem = "the installer failed: " + (" ".join(tail) or "no output")
            outcome.failed[skill.name] = problem
            if (root / SKILLS_DIR / skill.name).exists():
                runner(remove_argv([skill.name]), cwd=root, env=ENV, timeout=TIMEOUT_S)
    if local and outcome.installed:
        keep_local(root, outcome.installed)
    return outcome


def remove(root: Path, names: list[str], *, runner: Runner = proc.run) -> list[str]:
    """Remove skills from every agent. Returns the ones still on disk."""
    runner(remove_argv(names), cwd=root, env=ENV, timeout=TIMEOUT_S)
    return [n for n in names if (root / SKILLS_DIR / n).exists() or n in read_lock(root)]
