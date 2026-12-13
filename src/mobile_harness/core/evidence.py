"""Device test evidence: the screenshots and videos a tester agent saved, checked by the
core itself, and the core's own verdict on the test.

A tester's word is not enough. A check counts as passed only when a real image or video
file, made during this test and saved in the test's evidence folder, backs it. Every
criterion the plan says needs a screenshot, a video or a manual try must have such a check.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any

from .device_session import inside

MB = 1024 * 1024
MAX_IMAGE = 20 * MB
MAX_VIDEO = 300 * MB
MAX_FILES = 40
DEVICE_EVIDENCE = ("screenshot", "video", "manual")  # criteria a device test must show
RTL = {"ar", "he", "iw", "fa", "ur", "ps", "sd", "ug", "yi", "dv", "ckb"}


def kind_of(path: Path) -> str | None:
    """screenshot (PNG or JPEG), video (MP4 or MOV), or None, from the file's first bytes."""
    try:
        with path.open("rb") as handle:
            head = handle.read(12)
    except OSError:
        return None
    if head.startswith(b"\x89PNG\r\n\x1a\n") or head.startswith(b"\xff\xd8\xff"):
        return "screenshot"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "video"
    return None


def problem(name: str, folder: Path, started: float) -> str:
    """Why this file cannot count as evidence, or ""."""
    candidate = Path(name).expanduser()
    if not candidate.is_absolute():
        candidate = folder / candidate
    if candidate.is_symlink():
        return "a link, not a file"
    if not inside(str(candidate), str(folder)):
        return "not in the evidence folder"
    if not candidate.is_file():
        return "not found"
    kind = kind_of(candidate)
    if kind is None:
        return "not a PNG, JPEG, MP4 or MOV file"
    stat = candidate.stat()
    limit = MAX_VIDEO if kind == "video" else MAX_IMAGE
    if stat.st_size > limit:
        return f"too big ({stat.st_size // MB} MB)"
    if stat.st_mtime < started - 2:
        return "older than this device test"
    return ""


def _safe_name(name: str) -> str:
    stem = re.sub(r"[^\w.-]+", "-", name).strip("-.")
    return stem[-60:] or "file"


def collect(
    named: list[str], folder: Path, keep: Path, root: Path, prefix: str, started: float
) -> tuple[dict[str, str], list[str]]:
    """Check each file the tester named, and move the good ones from its evidence folder
    to `keep`. Returns the kept files (the name the tester used -> the path from the
    project root) and why the others were not kept."""
    kept: dict[str, str] = {}
    rejected: list[str] = []
    for name in dict.fromkeys(n for n in named if n.strip()):
        why = problem(name, folder, started)
        if not why and len(kept) >= MAX_FILES:
            why = f"more than {MAX_FILES} files"
        if why:
            rejected.append(f"{name}: {why}")
            continue
        source = Path(name).expanduser()
        source = Path(os.path.realpath(source if source.is_absolute() else folder / source))
        keep.mkdir(parents=True, exist_ok=True)
        target = keep / f"{prefix}-{len(kept) + 1:02d}-{_safe_name(source.name)}"
        shutil.move(str(source), str(target))
        kept[name] = target.relative_to(root).as_posix()
    return kept, rejected


def named_files(data: dict[str, Any]) -> list[str]:
    """Every file the tester's answer names, in order."""
    files = [e for c in data.get("checks", []) for e in c.get("evidence", [])]
    return files + [e for i in data.get("issues", []) for e in i.get("evidence", [])]


def device_criteria(plan: dict[str, Any] | None) -> list[int]:
    """The plan's criteria that only a device can show."""
    return [
        int(a["id"])
        for a in (plan or {}).get("acceptance", [])
        if a.get("evidence") in DEVICE_EVIDENCE
    ]


def judge(
    data: dict[str, Any], criteria: list[int], kept: dict[str, str], crashes: list[str]
) -> tuple[str, list[str]]:
    """The core's verdict: PASS, FAIL, PARTIAL or NOT_RUN, and the reasons in plain words.

    PASS needs: the tester says passed, at least one check, every check passed with a kept
    file, every device criterion shown, no serious issue, and no crash."""
    if crashes:
        return "FAIL", [f"The app crashed during the test: {crashes[0]}"]
    if data.get("status") == "could_not_run":
        return "NOT_RUN", list(data.get("could_not") or []) or [
            "The tester could not use the device."
        ]
    checks = data.get("checks", [])
    reasons = [f"Failed: {c['what']}" for c in checks if c.get("result") == "failed"]
    reasons += [
        f"{i['severity'].capitalize()} issue: {i['problem']}"
        for i in data.get("issues", [])
        if i.get("severity") in ("critical", "major")
    ]
    if reasons or data.get("status") == "failed":
        return "FAIL", reasons or [data.get("summary") or "The tester says it failed."]

    def backed(check: dict[str, Any]) -> bool:
        return any(name in kept for name in check.get("evidence", []))

    passed = [c for c in checks if c.get("result") == "passed"]
    reasons = [f"No screenshot or video shows: {c['what']}" for c in passed if not backed(c)]
    reasons += [
        f"Could not check: {c['what']}" for c in checks if c.get("result") == "could_not_check"
    ]
    shown = {c.get("ac") for c in passed if backed(c)}
    reasons += [f"AC{ac} was not shown on the device." for ac in criteria if ac not in shown]
    if not checks:
        reasons.append("It checked nothing.")
    if data.get("status") == "partial" and not reasons:
        reasons.append(data.get("summary") or "The tester did only part of it.")
    return ("PARTIAL", reasons) if reasons else ("PASS", [])


def rtl_locale(cfg: dict[str, Any]) -> str:
    """The app's first right-to-left language, or ""."""
    for locale in cfg.get("locales", {}).get("supported", []):
        if str(locale).replace("_", "-").split("-")[0].lower() in RTL:
            return str(locale)
    return ""
