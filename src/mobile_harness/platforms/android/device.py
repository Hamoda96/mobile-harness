"""Android devices through adb: the opt-in smoke launch and crash capture.

The harness does this itself, with zero tokens, and only when you turned it on
(`device.smoke_launch`, `device.crash_capture`). No agent touches the device.

- Smoke launch: after the checks pass, install the build on the connected device or
  emulator, open the app, wait a few seconds, and look for a crash.
- Crash capture: while you test a finished change, the app's crashes are read from the
  device's crash log and shown in the report.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ... import proc
from ...core.locks import LockBusy, file_lock
from ...paths import global_state_dir
from ..results import Crash, DeviceTarget, Installed, SmokeResult
from .project import AndroidProject, Module, _read, _strip_comments

EPOCH_LINE = re.compile(r"^\s*(?P<ts>\d{9,}\.\d+)\s")
PROCESS = re.compile(r"Process: (?P<process>[\w.:]+), PID: \d+")
FRAMEWORK = (
    "android.",
    "androidx.",
    "java.",
    "javax.",
    "kotlin.",
    "kotlinx.",
    "dalvik.",
    "com.android.",
)


@dataclass
class Device:
    serial: str
    state: str
    model: str = ""

    @property
    def label(self) -> str:
        return self.model.replace("_", " ") or self.serial


def adb_path(root: Path) -> str | None:
    found = shutil.which("adb")
    if found:
        return found
    from .doctor import _sdk_dir

    sdk, _ = _sdk_dir(root)
    if sdk is not None:
        candidate = sdk / "platform-tools" / ("adb.exe" if sys.platform == "win32" else "adb")
        if candidate.exists():
            return str(candidate)
    return None


def parse_devices(text: str) -> list[Device]:
    found = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2 or line.startswith(("List of devices", "*")):
            continue
        model = next((p.split(":", 1)[1] for p in parts[2:] if p.startswith("model:")), "")
        found.append(Device(parts[0], parts[1], model))
    return found


def choose_device(adb: str, wanted: str = "") -> tuple[Device | None, str]:
    out = proc.run([adb, "devices", "-l"], timeout=20)
    ready = [d for d in parse_devices(out.stdout) if d.state == "device"] if out.ok else []
    if wanted:
        match = next((d for d in ready if d.serial == wanted), None)
        return match, "" if match else f"device {wanted} is not connected"
    if not ready:
        return None, "no device or emulator is connected"
    if len(ready) > 1:
        serials = ", ".join(d.serial for d in ready)
        return None, f"{len(ready)} devices are connected; set device.serial to one of: {serials}"
    return ready[0], ""


def app_module(project: AndroidProject, configured: str = "") -> Module | None:
    if configured:
        return project.modules.get(configured)
    apps = [m for m in project.modules.values() if m.is_app]
    if len(apps) == 1:
        return apps[0]
    main = project.modules.get(":app")
    return main if main is not None and main.is_app else None


def application_id(module: Module, variant: str) -> str | None:
    """From AGP's output-metadata.json next to the APK, else from the build file."""
    apk_dir = module.dir / "build" / "outputs" / "apk"
    if apk_dir.is_dir():
        for meta in sorted(apk_dir.rglob("output-metadata.json")):
            try:
                data: dict[str, Any] = json.loads(meta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if str(data.get("variantName", "")).lower() == variant.lower() and data.get(
                "applicationId"
            ):
                return str(data["applicationId"])
    text = _strip_comments(_read(module.build_file)) if module.build_file else ""
    match = re.search(r"\bapplicationId\s*=?\s*[\"']([\w.]+)[\"']", text)
    return match.group(1) if match else (module.application_id or module.namespace)


def device_epoch(adb: str, serial: str) -> float | None:
    out = proc.run([adb, "-s", serial, "shell", "date", "+%s"], timeout=20)
    text = out.stdout.strip()
    return float(text) if out.ok and text.isdigit() else None


def _belongs(process: str, app_id: str | None) -> bool:
    if not app_id:
        return True
    return process == app_id or process.startswith((f"{app_id}.", f"{app_id}:"))


def parse_crashes(text: str, app_id: str | None, since: float | None = None) -> list[Crash]:
    """FATAL EXCEPTION blocks from `logcat -v epoch`, for the app's processes only."""
    blocks: list[list[str]] = []
    for raw in text.splitlines():
        if since is not None and (stamp := EPOCH_LINE.match(raw)) and float(stamp["ts"]) < since:
            continue
        if "AndroidRuntime:" not in raw:
            continue
        message = raw.split("AndroidRuntime:", 1)[1].strip()
        if message.startswith("FATAL EXCEPTION"):
            blocks.append([message])
        elif blocks:
            blocks[-1].append(message)
    crashes = []
    for lines in blocks:
        process = next((m["process"] for line in lines if (m := PROCESS.search(line))), "")
        if not _belongs(process, app_id):
            continue
        body = [line for line in lines[1:] if not PROCESS.search(line)]
        exception = next((line for line in body if not line.startswith("at ")), "a crash")
        frames = [line[3:] for line in body if line.startswith("at ")]
        own = [f for f in frames if not f.startswith(FRAMEWORK)]
        at = (own or frames or [""])[0]
        crashes.append(Crash(process, exception, at, lines[:40]))
    return crashes


def crashes_since(adb: str, serial: str, since: float, app_id: str | None) -> list[Crash]:
    for buffer in ("crash", "main"):
        out = proc.run([adb, "-s", serial, "logcat", "-d", "-b", buffer, "-v", "epoch"], timeout=30)
        if out.ok:
            return parse_crashes(out.stdout, app_id, since)
    return []


def device_lock(serial: str) -> Path:
    """One job per device, across projects: smoke launches and device tests."""
    safe_serial = re.sub(r"[^\w.-]", "_", serial)
    return global_state_dir() / "locks" / f"device-{safe_serial}.lock"


def choose_target(
    root: Path, project: AndroidProject, cfg: dict[str, Any]
) -> tuple[DeviceTarget | None, str]:
    """The connected device to use for the app, or why there is none."""
    adb = adb_path(root)
    if adb is None:
        return None, "adb was not found"
    if app_module(project, str(cfg.get("project", {}).get("app_module") or "")) is None:
        return None, "no single app module (set project.app_module)"
    device, why = choose_device(adb, str(cfg.get("device", {}).get("serial") or ""))
    if device is None:
        return None, why
    return DeviceTarget("android", device.serial, device.label, device_lock(device.serial)), ""


def install_app(
    root: Path,
    project: AndroidProject,
    cfg: dict[str, Any],
    target: DeviceTarget,
    *,
    timeout_s: float,
    install: Any = None,
) -> Installed:
    """Build and install the app on the target with Gradle. Hold the target's lock.
    `install` runs Gradle (tests pass their own)."""
    from .checks import _module_variant, gradle

    module = app_module(project, str(cfg.get("project", {}).get("app_module") or ""))
    if module is None:
        return Installed(False, "no single app module (set project.app_module)")
    variant = str(cfg.get("project", {}).get("variant") or "debug")
    task = f"{module.path}:install{_module_variant(module, variant)}"
    run_gradle = install or gradle
    installed = run_gradle(root, [task], timeout_s, 30 * 60, {"ANDROID_SERIAL": target.ident})
    if not installed.ok:
        tail = (installed.stdout + installed.stderr).strip().splitlines()[-1:] or [""]
        return Installed(False, f"{task} failed ({tail[0][:200]})")
    app_id = application_id(module, variant)
    if not app_id:
        return Installed(False, "the app's id is unknown")
    return Installed(True, f"Installed {app_id} on {target.label}.", app_id)


def smoke_launch(
    root: Path,
    project: AndroidProject,
    cfg: dict[str, Any],
    *,
    timeout_s: float,
    install: Any = None,
) -> SmokeResult:
    """Install, open the app, wait, and look for a crash. `install` runs Gradle (tests
    pass their own)."""
    target, why = choose_target(root, project, cfg)
    if target is None:
        return SmokeResult("SKIPPED", f"Smoke launch skipped: {why}.")
    return smoke_on(
        root,
        target,
        cfg,
        lambda: install_app(root, project, cfg, target, timeout_s=timeout_s, install=install),
    )


def smoke_on(root: Path, target: DeviceTarget, cfg: dict[str, Any], install: Any) -> SmokeResult:
    """Hold the device, install the build (`install()` -> Installed), open the app, wait,
    and look for a crash. Any app: Android, Flutter or React Native."""
    adb = adb_path(root) or "adb"
    seconds = float(cfg.get("device", {}).get("smoke_seconds", 8))
    try:
        with file_lock(target.lock, f"smoke launch for {root.name}", timeout_s=60, poll_s=2):
            installed = install()
            if not installed.ok:
                return SmokeResult("SKIPPED", f"Smoke launch skipped: {installed.message}.")
            app_id = installed.app_id
            since = device_epoch(adb, target.ident) or time.time()
            opened = proc.run(
                [adb, "-s", target.ident, "shell", "monkey", "-p", app_id]
                + ["-c", "android.intent.category.LAUNCHER", "1"],
                timeout=60,
            )
            if not opened.ok or "No activities found" in opened.stdout + opened.stderr:
                return SmokeResult("SKIPPED", f"Smoke launch skipped: could not open {app_id}.")
            time.sleep(seconds)
            crashes = crashes_since(adb, target.ident, since, app_id)
            alive = proc.run([adb, "-s", target.ident, "shell", "pidof", app_id], timeout=20)
    except LockBusy:
        return SmokeResult("SKIPPED", "Smoke launch skipped: the device is busy.")
    if crashes:
        crash = crashes[0]
        return SmokeResult(
            "FAIL",
            f"The app crashed on launch on {target.label}: {crash.short()}",
            crash,
        )
    note = "" if alive.stdout.strip() else " It was not running at the end (it may close itself)."
    return SmokeResult(
        "PASS",
        f"The app opened on {target.label} and ran {seconds:g} s without a crash.{note}",
    )


def clock(root: Path, serial: str) -> float:
    """The device's time now (its crash log uses it), else this computer's."""
    adb = adb_path(root)
    return (device_epoch(adb, serial) if adb else None) or time.time()


def crashes_during(root: Path, serial: str, since: float, app_id: str) -> list[Crash]:
    adb = adb_path(root)
    return crashes_since(adb, serial, since, app_id) if adb else []


def capture_point(
    root: Path, project: AndroidProject, cfg: dict[str, Any]
) -> dict[str, Any] | None:
    """Where crash capture starts: the device, its clock now, and the app's id."""
    adb = adb_path(root)
    module = app_module(project, str(cfg.get("project", {}).get("app_module") or ""))
    if adb is None or module is None:
        return None
    device, _ = choose_device(adb, str(cfg.get("device", {}).get("serial") or ""))
    since = device_epoch(adb, device.serial) if device else None
    if device is None or since is None:
        return None
    variant = str(cfg.get("project", {}).get("variant") or "debug")
    return {
        "serial": device.serial,
        "device": device.label,
        "since": since,
        "app_id": application_id(module, variant),
    }


def captured_crashes(root: Path, point: dict[str, Any]) -> list[Crash]:
    adb = adb_path(root)
    if adb is None:
        return []
    return crashes_since(adb, point["serial"], float(point["since"]), point.get("app_id"))
