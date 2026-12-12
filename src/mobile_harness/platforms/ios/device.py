"""iOS simulators: the opt-in smoke launch and crash capture.

The harness does this itself, with zero tokens, and only when you turned it on
(`device.smoke_launch`, `device.crash_capture`). No agent touches a simulator.

- Smoke launch: after the iOS checks pass, build the app for the checks' simulator,
  install it, open it, wait a few seconds, and look for a crash report.
- Crash capture: while you test a finished change on a simulator, the app's crash reports
  are read from this Mac. Every simulator writes them to ~/Library/Logs/DiagnosticReports.
"""

from __future__ import annotations

import json
import plistlib
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ... import proc
from ...core.locks import LockBusy, file_lock, pid_alive
from ...paths import global_state_dir
from ..results import Crash, SmokeResult
from . import simulator
from .checks import IosPlan, state_dir, xcodebuild_argv
from .project import IosProject, Target, load

CRASH_TYPES = ("309", "109")  # .ips bug types of a crash (JSON and the older text form)
STAMP = re.compile(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(?:\.\d+)?\s*([+-]\d{4})")
LAUNCHED = re.compile(r":\s*(\d+)\s*$")


@dataclass
class App:
    path: Path  # the built .app
    bundle_id: str
    executable: str


def reports_dir() -> Path:
    return Path.home() / "Library" / "Logs" / "DiagnosticReports"


def app_target(project: IosProject, scheme_name: str = "") -> Target | None:
    """The app a scheme runs: its launch target, else its only app."""
    scheme = project.scheme(scheme_name)
    if scheme is not None and scheme.launch:
        target = project.targets.get(scheme.launch)
        if target is not None and target.is_app:
            return target
    named = project.targets.get(scheme_name)
    if named is not None and named.is_app:
        return named
    apps = project.apps()
    if scheme is not None:
        in_scheme = [t for t in apps if t.name in scheme.build]
        if len(in_scheme) == 1:
            return in_scheme[0]
    return apps[0] if len(apps) == 1 else None


def _product(target: Target) -> str:
    name = target.settings.get("PRODUCT_NAME", "") or target.name
    return target.name if "$" in name else name


def read_info(app: Path) -> dict[str, Any] | None:
    try:
        with (app / "Info.plist").open("rb") as handle:
            data = plistlib.load(handle)
    except (OSError, ValueError, plistlib.InvalidFileException):
        return None
    return data if isinstance(data, dict) and data.get("CFBundleIdentifier") else None


def built_app(folder: Path, target: Target) -> App | None:
    """The newest simulator build of the app in the checks' DerivedData."""
    products = folder / "DerivedData" / "Build" / "Products"
    found = list(products.glob(f"*-iphonesimulator/{_product(target)}.app"))
    if not found:
        found = list(products.glob("*-iphonesimulator/*.app"))
        found = found if len(found) == 1 else []
    for path in sorted(found, key=lambda p: p.stat().st_mtime, reverse=True):
        info = read_info(path)
        if info is not None:
            executable = str(info.get("CFBundleExecutable") or path.stem)
            return App(path, str(info["CFBundleIdentifier"]), executable)
    return None


# ---- crash reports -----------------------------------------------------------------------


def parse_report(text: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """An .ips file: one line of JSON metadata, then the report as JSON."""
    head, _, body = text.partition("\n")
    try:
        header = json.loads(head)
        data = json.loads(body) if body.strip() else {}
    except ValueError:
        return None
    if not isinstance(header, dict) or not isinstance(data, dict):
        return None
    return header, data


def report_time(header: dict[str, Any], body: dict[str, Any]) -> float | None:
    for value in (body.get("captureTime"), header.get("timestamp")):
        match = STAMP.search(str(value or ""))
        if match:
            stamp = datetime.strptime(f"{match[1]} {match[2]}", "%Y-%m-%d %H:%M:%S %z")
            return stamp.timestamp()
    return None


def _belongs(bundle: str, process: str, bundle_id: str, executable: str) -> bool:
    if bundle_id and bundle:
        return bundle == bundle_id or bundle.startswith(f"{bundle_id}.")
    return bool(executable) and process == executable


def crash_from_report(
    header: dict[str, Any], body: dict[str, Any], bundle_id: str, executable: str
) -> Crash | None:
    """The app's crash in a report, or None for another process or another kind of report."""
    if str(header.get("bug_type", "309")) not in CRASH_TYPES:
        return None
    bundle = str(header.get("bundleID") or "")
    process = str(body.get("procName") or header.get("app_name") or header.get("name") or "")
    if not _belongs(bundle, process, bundle_id, executable):
        return None
    exception = body.get("exception") if isinstance(body.get("exception"), dict) else {}
    kind = str(exception.get("type") or "")
    if exception.get("signal"):
        kind = f"{kind} ({exception['signal']})".strip()
    asi = body.get("asi") if isinstance(body.get("asi"), dict) else {}
    messages = [
        str(m).strip()
        for values in asi.values()
        if isinstance(values, list)
        for m in values
        if str(m).strip()
    ]
    termination = body.get("termination") if isinstance(body.get("termination"), dict) else {}
    reason = messages[0] if messages else str(termination.get("indicator") or "")
    title = reason.splitlines()[0][:300] if reason else (kind or "a crash")
    images = [i if isinstance(i, dict) else {} for i in body.get("usedImages") or []]

    def image(frame: dict[str, Any]) -> dict[str, Any]:
        index = frame.get("imageIndex")
        return images[index] if isinstance(index, int) and 0 <= index < len(images) else {}

    def describe(frame: dict[str, Any]) -> str:
        name = str(image(frame).get("name") or "?")
        symbol = str(frame.get("symbol") or f"{name} + {frame.get('imageOffset', 0)}")
        source, line = frame.get("sourceFile"), frame.get("sourceLine")
        return f"{symbol} ({Path(str(source)).name}:{line})" if source and line else symbol

    threads = [t for t in body.get("threads") or [] if isinstance(t, dict)]
    faulting = body.get("faultingThread")
    if isinstance(faulting, int) and 0 <= faulting < len(threads):
        crashed = threads[faulting]
    else:
        crashed = next((t for t in threads if t.get("triggered")), {})
    frames = body.get("lastExceptionBacktrace") or crashed.get("frames") or []
    frames = [f for f in frames if isinstance(f, dict)]
    own = [f for f in frames if ".app/" in str(image(f).get("path") or "")]
    at = describe((own or frames)[0]) if frames else ""
    lines = [f"Process: {process}"]
    lines += [f"Exception: {kind}"] if kind else []
    lines += [f"Reason: {m}" for m in messages[:3]]
    lines += [
        f"{number} {image(frame).get('name') or '?'} {describe(frame)}"
        for number, frame in enumerate(frames[:25])
    ]
    return Crash(process, title, at, lines[:40])


def mac_crashes(
    since: float, bundle_id: str, executable: str, folder: Path | None = None
) -> list[Crash]:
    """The app's crash reports this Mac wrote since then (all simulators write them here)."""
    folder = folder or reports_dir()
    try:
        recent = [p for p in folder.glob("*.ips") if p.stat().st_mtime >= since - 2]
    except OSError:
        return []
    crashes = []
    for path in sorted(recent, key=lambda p: p.stat().st_mtime):
        try:
            parsed = parse_report(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        if parsed is None:
            continue
        stamp = report_time(*parsed)
        if stamp is not None and stamp < since - 2:
            continue
        crash = crash_from_report(*parsed, bundle_id, executable)
        if crash is not None:
            crashes.append(crash)
    return crashes


# ---- smoke launch --------------------------------------------------------------------------


def _simctl(*args: str, timeout: float = 120) -> proc.Result:
    return proc.run(["xcrun", "simctl", *args], timeout=timeout)


def _last_line(result: proc.Result) -> str:
    lines = (result.stdout + result.stderr).strip().splitlines()
    return lines[-1][:200] if lines else "no output"


def smoke_launch(
    root: Path,
    plan: IosPlan,
    cfg: dict[str, Any],
    *,
    timeout_s: float,
    wait_for_lock_s: float = 30 * 60,
) -> SmokeResult:
    """Build the app for the simulator, install it, open it, wait, look for a crash."""
    if not simulator.on_mac():
        return SmokeResult("SKIPPED", "Smoke launch skipped: iOS needs a Mac.")
    project = load(root)
    target = app_target(project, plan.scheme) if project is not None and plan.scheme else None
    if target is None:
        return SmokeResult("SKIPPED", "Smoke launch skipped: the scheme has no app to open.")
    chosen = simulator.choose(simulator.available(), str(cfg.get("ios", {}).get("simulator") or ""))
    if chosen is None:
        return SmokeResult("SKIPPED", "Smoke launch skipped: no iOS simulator is available.")
    seconds = float(cfg.get("device", {}).get("smoke_seconds", 8))
    folder = state_dir(root)
    build_plan = IosPlan(scheme=plan.scheme, container=plan.container, build=True)
    argv = xcodebuild_argv(build_plan, simulator.destination(chosen), folder, result_bundle=False)
    locks = global_state_dir() / "locks"
    try:
        with file_lock(
            locks / "build.lock",
            f"Xcode build in {root.name}",
            timeout_s=wait_for_lock_s,
            poll_s=2,
        ):
            built = proc.run(argv, cwd=root, timeout=timeout_s)
        if not built.ok:
            return SmokeResult(
                "SKIPPED", f"Smoke launch skipped: building the app failed ({_last_line(built)})."
            )
        app = built_app(folder, target)
        if app is None:
            return SmokeResult("SKIPPED", "Smoke launch skipped: the built app was not found.")
        safe_udid = re.sub(r"[^\w.-]", "_", chosen.udid)
        lock = locks / f"simulator-{safe_udid}.lock"
        with file_lock(lock, f"smoke launch for {root.name}", timeout_s=60, poll_s=2):
            if not _simctl("bootstatus", chosen.udid, "-b", timeout=300).ok:
                return SmokeResult(
                    "SKIPPED", f"Smoke launch skipped: {chosen.label} did not start."
                )
            installed = _simctl("install", chosen.udid, str(app.path), timeout=300)
            if not installed.ok:
                return SmokeResult(
                    "SKIPPED",
                    f"Smoke launch skipped: could not install the app ({_last_line(installed)}).",
                )
            _simctl("terminate", chosen.udid, app.bundle_id, timeout=60)
            since = time.time()
            opened = _simctl("launch", chosen.udid, app.bundle_id, timeout=120)
            if not opened.ok:
                return SmokeResult(
                    "SKIPPED", f"Smoke launch skipped: could not open {app.bundle_id}."
                )
            match = LAUNCHED.search(opened.stdout.strip())
            pid = int(match.group(1)) if match else 0
            time.sleep(seconds)
            alive = pid_alive(pid) if pid else True
            crashes = mac_crashes(since, app.bundle_id, app.executable)
            for _ in range(10):  # a crash report is written a moment after the crash
                if crashes or alive:
                    break
                time.sleep(1)
                crashes = mac_crashes(since, app.bundle_id, app.executable)
    except LockBusy:
        return SmokeResult("SKIPPED", "Smoke launch skipped: the simulator or Xcode is busy.")
    if crashes:
        crash = crashes[0]
        return SmokeResult(
            "FAIL", f"The app crashed on launch on {chosen.label}: {crash.short()}", crash
        )
    note = "" if alive else " It was not running at the end (it may close itself)."
    return SmokeResult(
        "PASS", f"The app opened on {chosen.label} and ran {seconds:g} s without a crash.{note}"
    )


# ---- crash capture -------------------------------------------------------------------------


def capture_point(root: Path, cfg: dict[str, Any]) -> dict[str, Any] | None:
    """Where crash capture starts: now, and how to recognise the app's reports."""
    if not simulator.on_mac():
        return None
    project = load(root)
    scheme = str(cfg.get("ios", {}).get("scheme") or "")
    target = app_target(project, scheme) if project is not None else None
    if target is None:
        return None
    app = built_app(state_dir(root), target)
    if app is not None:
        bundle_id, executable = app.bundle_id, app.executable
    else:
        bundle_id = target.settings.get("PRODUCT_BUNDLE_IDENTIFIER", "")
        bundle_id = "" if "$" in bundle_id else bundle_id
        executable = _product(target)
    return {
        "device": "iOS simulators on this Mac",
        "since": time.time(),
        "app_id": bundle_id,
        "process": executable,
    }


def captured_crashes(point: dict[str, Any]) -> list[Crash]:
    return mac_crashes(
        float(point["since"]), str(point.get("app_id") or ""), str(point.get("process") or "")
    )
