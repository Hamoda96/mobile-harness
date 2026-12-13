"""The code map: a graph of the project's code, so the team reads fewer files.

Graphify (github.com/Graphify-Labs/graphify, Apache-2.0) builds it on this computer from the
code alone: classes, functions, calls, imports and tests, in about 40 languages, Kotlin and
Swift included. Agents ask it where things are (`mobile-harness map def LoginViewModel`)
and open only the files it points to.

How it stays private and cheap:
- code only (`--code-only`): docs and images, which Graphify would send to an AI model,
  are skipped;
- every AI backend is off (`GRAPHIFY_BACKEND=none`), whatever API keys the computer has;
- no query log (`GRAPHIFY_QUERY_LOG_DISABLE=1`); Graphify sends no telemetry;
- the map lives in `.mobile-harness/map/`, hidden from git;
- it is brought up to date before each agent's turn, with no tokens.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from . import proc
from .paths import ProjectPaths

PACKAGE = "graphifyy"  # the official package (double y); other graphify* packages are not it
VERSION = "0.9.129"  # the reviewed version
CLI = "graphify"
URL = "https://github.com/Graphify-Labs/graphify"
LICENSE = "Apache-2.0"
BUILD_TIMEOUT_S = 900.0
LOOKUP_TIMEOUT_S = 120.0

# The lookups anyone may run: they only read the map. (words, usage, what it gives)
LOOKUPS: dict[str, tuple[int, str, str]] = {
    "def": (1, "<Name>", "where a class or function is defined (file:line)"),
    "callers": (1, "<Name>", "every place that calls it"),
    "callees": (1, "<Name>", "what it calls"),
    "tests": (1, "<Name>", "the tests that exercise it"),
    "importers": (1, "<file>", "the files that import a file or module"),
    "outline": (1, "<file>", "a file's classes and functions, with line numbers"),
    "chain": (2, "<from> <to>", "the call path from one function to another"),
    "path": (2, "<from> <to>", "how two things connect"),
    "explain": (1, "<Name>", "one thing and what it touches"),
    "affected": (1, "<Name>", "what a change to it can break"),
    "query": (1, '"<question>"', "the code around a question in plain words (a bigger answer)"),
}
# Lookups that take --depth, and the one that takes --budget (Graphify's token cap).
DEPTH = frozenset({"callers", "affected", "query"})
BUDGET = frozenset({"query"})

ROLES = ("planner", "implementer", "qa")  # the agents that read code
ROLE_TIP = {
    "planner": "Use it to find every place the request touches before you plan.",
    "implementer": "Before you change a function's signature, look up its callers.",
    "qa": "For each changed class or function, look up its callers and tests.",
}

Runner = Callable[..., proc.Result]


def enabled(cfg: dict[str, Any]) -> bool:
    return cfg.get("map", {}).get("enabled") is True


def folder(root: Path) -> Path:
    return ProjectPaths(root).dir / "map"


def graph_file(root: Path) -> Path:
    return folder(root) / "graph.json"


def env(root: Path) -> dict[str, str]:
    """Graphify's settings for every run: our folder, no AI backend, no query log."""
    return {
        "GRAPHIFY_OUT": str(folder(root).resolve()),
        "GRAPHIFY_BACKEND": "none",
        "GRAPHIFY_QUERY_LOG_DISABLE": "1",
    }


def executable() -> str | None:
    return shutil.which(CLI)


def version(runner: Runner | None = None) -> str | None:
    exe = executable()
    if exe is None:
        return None
    out = (runner or proc.run)([exe, "--version"], timeout=60)
    words = out.stdout.split()
    return words[-1] if out.ok and words else None


# ---- installing Graphify ---------------------------------------------------------------------


def install_argv() -> list[str] | None:
    """The reviewed version, with uv (preferred) or pipx; None when neither is installed.
    `--force` replaces another version that is already installed."""
    spec = f"{PACKAGE}=={VERSION}"
    if uv := shutil.which("uv"):
        return [uv, "tool", "install", "--force", spec]
    if pipx := shutil.which("pipx"):
        return [pipx, "install", "--force", spec]
    return None


def install(runner: Runner | None = None) -> tuple[bool, str]:
    argv = install_argv()
    if argv is None:
        return False, (
            f"neither uv nor pipx is installed. Install one, then run: "
            f"uv tool install {PACKAGE}=={VERSION}"
        )
    out = (runner or proc.run)(argv, timeout=BUILD_TIMEOUT_S)
    if not out.ok:
        tail = (out.stderr or out.stdout).strip().splitlines()[-3:]
        return False, "the install failed: " + (" ".join(tail) or "no output")
    if executable() is None:
        return False, (
            "it is installed, but `graphify` is not on your PATH yet "
            "(uv: run `uv tool update-shell`, then open a new terminal)"
        )
    return True, f"Graphify {VERSION} installed"


# ---- building and refreshing -------------------------------------------------------------------


@dataclass
class Built:
    ok: bool
    message: str
    duration_s: float = 0.0


def build(root: Path, runner: Runner | None = None) -> Built:
    """Build the map from scratch: code only, on this computer."""
    exe = executable()
    if exe is None:
        return Built(False, "Graphify is not installed (mobile-harness map install)")
    folder(root).mkdir(parents=True, exist_ok=True)
    argv = [exe, "extract", str(root), "--code-only"]
    out = (runner or proc.run)(argv, cwd=root, env=env(root), timeout=BUILD_TIMEOUT_S)
    return _built(root, out, "built")


def update(root: Path, runner: Runner | None = None) -> Built:
    """Bring the map up to date: only the files that changed are read again. `--force`
    keeps it true to the code when code was deleted."""
    exe = executable()
    if exe is None:
        return Built(False, "Graphify is not installed (mobile-harness map install)")
    if not graph_file(root).exists():
        return build(root, runner)
    argv = [exe, "update", str(root), "--force"]
    out = (runner or proc.run)(argv, cwd=root, env=env(root), timeout=BUILD_TIMEOUT_S)
    return _built(root, out, "updated")


def _built(root: Path, out: proc.Result, done: str) -> Built:
    if out.timed_out:
        return Built(False, "Graphify took too long", out.duration_s)
    if not out.ok or not graph_file(root).exists():
        tail = (out.stderr or out.stdout).strip().splitlines()[-2:]
        return Built(False, "Graphify failed: " + (" ".join(tail) or "no output"), out.duration_s)
    found = stats(root)
    size = f"{found.nodes} symbols, {found.links} links" if found else "done"
    return Built(True, f"{done}: {size} ({out.duration_s:.0f}s)", out.duration_s)


def refresh(root: Path, cfg: dict[str, Any], log: Any = None, runner: Runner | None = None) -> bool:
    """Before an agent's turn: bring the map up to date. True when it is current."""
    if not enabled(cfg) or executable() is None:
        return False
    result = update(root, runner)
    if log is not None:
        log.event("map", ok=result.ok, message=result.message, seconds=round(result.duration_s, 1))
    return result.ok


# ---- what is in it ---------------------------------------------------------------------------


@dataclass
class Stats:
    nodes: int
    links: int
    updated: datetime


def stats(root: Path) -> Stats | None:
    path = graph_file(root)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        updated = datetime.fromtimestamp(path.stat().st_mtime)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    nodes = data.get("nodes")
    links = data.get("links", data.get("edges"))
    return Stats(
        len(nodes) if isinstance(nodes, list) else 0,
        len(links) if isinstance(links, list) else 0,
        updated,
    )


def lookup_problem(action: str, words: list[str]) -> str | None:
    """Why `mobile-harness map <action> <words>` is not a lookup, or None."""
    if action not in LOOKUPS:
        return f"unknown lookup: {action}"
    count, usage, _ = LOOKUPS[action]
    if len(words) != count:
        return f"usage: mobile-harness map {action} {usage}"
    if any(word.startswith("-") for word in words):
        return "a name cannot start with '-'"  # Graphify would read it as one of its options
    return None


def lookup(
    root: Path,
    action: str,
    words: list[str],
    *,
    depth: int | None = None,
    budget: int | None = None,
    cwd: Path | None = None,
    runner: Runner | None = None,
) -> proc.Result:
    """Run one read-only lookup. Graphify's exit codes: 0 found, 3 ambiguous, 4 not found.
    Its hints name its own command; they are rewritten to this one, which finds the map."""
    argv = [executable() or CLI, action, *words]
    if depth is not None and action in DEPTH:
        argv += ["--depth", str(depth)]
    if budget is not None and action in BUDGET:
        argv += ["--budget", str(budget)]
    out = (runner or proc.run)(argv, cwd=cwd or root, env=env(root), timeout=LOOKUP_TIMEOUT_S)
    out.stdout = out.stdout.replace("`graphify ", "`mobile-harness map ")
    out.stderr = out.stderr.replace("`graphify ", "`mobile-harness map ")
    return out


# ---- what the team is told ----------------------------------------------------------------------


def role_note(root: Path, role: str, *, fresh: bool = True) -> str:
    """The code map section of a role's prompt, when the project has a map."""
    if role not in ROLES or not graph_file(root).exists():
        return ""
    stale = (
        ""
        if fresh
        else "\nIt could not be brought up to date for this turn: it may miss recent changes."
    )
    return (
        "\n\n## Code map\n\n"
        "A map of this project's code, built on this computer and brought up to date before "
        "your turn. Ask it before you search or open files: its answers are short.\n"
        "- `mobile-harness map def <Name>`: where a class or function is defined (file:line)\n"
        "- `mobile-harness map callers <Name>` and `map callees <Name>`: who calls it, what "
        "it calls\n"
        "- `mobile-harness map tests <Name>`: the tests that exercise it\n"
        "- `mobile-harness map importers <file>` and `map outline <file>`: who imports a "
        "file, and its symbols\n"
        '- `mobile-harness map query "<question>"`: the code around a question (a bigger '
        "answer)\n"
        f"{ROLE_TIP[role]} The map can miss a link (a constructor call, reflection, generated "
        "code): read the file before you rely on an answer." + stale
    )


def rules_note(root: Path, cfg: dict[str, Any]) -> str:
    """A line for the Lead's instructions, when the map is on."""
    if not enabled(cfg):
        return ""
    return (
        "\nCode map: to find code, ask it before you search or read files: "
        "`mobile-harness map def|callers|callees|tests <Name>`, "
        "`mobile-harness map importers|outline <file>`, or "
        '`mobile-harness map query "<question>"`. `mobile-harness map update` refreshes it '
        "(the team's turns refresh it on their own).\n"
    )


def describe(root: Path, cfg: dict[str, Any], runner: Runner | None = None) -> list[str]:
    """`mobile-harness map`: what it is, whether it is on, and how to use it."""
    lines = [
        "The code map: Graphify builds a graph of this project's code on this computer",
        "(code only, no AI, no network). The team asks it where things are, so it reads",
        "fewer files.",
        "",
    ]
    lines += [
        f"{'✓' if ok else '✗' if ok is False else '-'} {text}"
        for ok, text, _ in status(root, cfg, runner)
    ]
    if enabled(cfg) and graph_file(root).exists():
        lines.append("")
        lines.append("Lookups:")
        lines += [
            f"  mobile-harness map {name} {usage}: {about}"
            for name, (_, usage, about) in LOOKUPS.items()
        ]
    return lines


def status(
    root: Path, cfg: dict[str, Any], runner: Runner | None = None
) -> list[tuple[bool | None, str, str]]:
    """(ok, detail, fix) lines for `mobile-harness doctor` and `mobile-harness map`."""
    installed = version(runner)
    on = enabled(cfg)
    if installed is None:
        if on:
            return [(False, "on, but Graphify is not installed", "mobile-harness map install")]
        return [(None, "off (Graphify is not installed)", "mobile-harness map install")]
    lines: list[tuple[bool | None, str, str]] = []
    if installed != VERSION:
        lines.append(
            (
                None,
                f"Graphify {installed} is installed; the reviewed version is {VERSION}",
                "mobile-harness map install",
            )
        )
    if not on:
        lines.append((None, f"off (Graphify {installed} is installed)", "mobile-harness map on"))
        return lines
    found = stats(root)
    if found is None:
        lines.append((False, "on, but it is not built yet", "mobile-harness map update"))
        return lines
    age = _age(found.updated)
    lines.append(
        (True, f"on: {found.nodes} symbols, {found.links} links, updated {age} (Graphify)", "")
    )
    return lines


def _age(when: datetime) -> str:
    minutes = int((datetime.now() - when).total_seconds() // 60)
    if minutes < 1:
        return "just now"
    if minutes < 120:
        return f"{minutes} min ago"
    hours = minutes // 60
    return f"{hours} h ago" if hours < 48 else f"{hours // 24} days ago"


def remove(root: Path) -> None:
    shutil.rmtree(folder(root), ignore_errors=True)
