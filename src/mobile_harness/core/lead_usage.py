"""What the Lead spent while a task was open, read from Claude Code's own transcripts.

The team's runs go through the harness, so the ledger counts them. The Lead runs in your
own Claude Code session, which the harness never sees. Claude Code writes every session
to `<config dir>/projects/<project path>/<session>.jsonl`, with the usage of each model
reply. This module adds up the replies in this project's sessions that fall inside the
task's time, leaving out the team's own sessions (their ids are in the ledger).

It reads only token counts and times, never the conversation. Codex and Antigravity keep
no comparable record, so a Lead there is not counted.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from .ledger import Usage

MAX_FILE_BYTES = 64 * 1024 * 1024  # a transcript larger than this is skipped
_NOT_ALNUM = re.compile(r"[^A-Za-z0-9]")


def project_folder_name(root: Path) -> str:
    """Claude Code's folder name for a project: every character but letters and digits
    becomes '-'."""
    return _NOT_ALNUM.sub("-", str(root))


def config_dirs(extra: Iterable[Path] = ()) -> list[Path]:
    """Where Claude Code keeps its data: CLAUDE_CONFIG_DIR, ~/.claude, and any profiles."""
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    candidates = [Path(env).expanduser()] if env else []
    candidates += [Path.home() / ".claude", *extra]
    found: list[Path] = []
    for path in candidates:
        if path not in found:
            found.append(path)
    return found


def _when(text: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def transcripts(root: Path, dirs: Iterable[Path]) -> list[Path]:
    names = {project_folder_name(root), project_folder_name(root.resolve())}
    shell = os.environ.get("PWD")  # the path as typed, before links are resolved
    if shell and Path(shell).resolve() == root.resolve():
        names.add(project_folder_name(Path(shell)))
    files: list[Path] = []
    for base in dirs:
        for name in names:
            folder = base / "projects" / name
            if folder.is_dir():
                files += [p for p in sorted(folder.glob("*.jsonl")) if p not in files]
    return files


def usage_between(
    files: Iterable[Path], start: str, end: str, exclude: set[str] | frozenset[str] = frozenset()
) -> Usage:
    """The model replies in `files` timed from `start` to `end`, in sessions not in
    `exclude`. Each reply counts once, though Claude Code writes one line per block."""
    since, until = _when(start), _when(end)
    if since is None or until is None:
        return Usage()
    total = Usage()
    seen: set[tuple[str, str]] = set()
    for path in files:
        if path.stem in exclude:
            continue
        try:
            stat = path.stat()
            if stat.st_size > MAX_FILE_BYTES or stat.st_mtime < since.timestamp():
                continue  # untouched since the task started
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if '"usage"' not in line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict) or entry.get("type") != "assistant":
                continue
            if str(entry.get("sessionId") or path.stem) in exclude:
                continue
            moment = _when(str(entry.get("timestamp") or ""))
            if moment is None or not since <= moment <= until:
                continue
            message = entry.get("message") or {}
            usage = message.get("usage") if isinstance(message, dict) else None
            if not isinstance(usage, dict):
                continue
            key = (str(message.get("id") or ""), str(entry.get("requestId") or ""))
            if key != ("", ""):
                if key in seen:
                    continue
                seen.add(key)
            total = total + Usage(
                input_tokens=_int(usage.get("input_tokens")),
                output_tokens=_int(usage.get("output_tokens")),
                cache_read_tokens=_int(usage.get("cache_read_input_tokens")),
                cache_write_tokens=_int(usage.get("cache_creation_input_tokens")),
            )
    return total


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def for_task(
    root: Path,
    start: str,
    end: str,
    team_sessions: set[str],
    extra_dirs: Iterable[Path] = (),
) -> Usage:
    """The Lead's Claude Code spend for one task. Never raises."""
    try:
        return usage_between(transcripts(root, config_dirs(extra_dirs)), start, end, team_sessions)
    except Exception:  # noqa: BLE001 - spend is a report, never in the way of the task
        return Usage()
