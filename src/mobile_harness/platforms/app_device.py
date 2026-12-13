"""Flutter and React Native apps on a device: build, install, smoke launch and crash
capture, for zero tokens. The device side is Android's and iOS's own (adb, simctl);
only the build differs.

- Flutter: `flutter build apk --debug` and `flutter build ios --simulator --debug`. A
  debug build runs on its own.
- React Native: the release build by default (`gradlew app:assembleRelease`, xcodebuild
  Release for the simulator), because a debug build loads its JavaScript from Metro. With
  `react_native.device_build: debug`, the debug build is used when Metro is running, and
  the device is pointed at it (`adb reverse`).
- An Expo app whose android/ and ios/ come from `expo prebuild` has nothing to build
  here until those folders exist.
"""

from __future__ import annotations

import hashlib
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .. import proc
from ..core.locks import file_lock
from ..paths import global_state_dir
from .android import device as android_device
from .flutter import project as flutter_project
from .ios import device as ios_device
from .ios import project as ios_project
from .ios import simulator
from .react_native import project as rn_project
from .results import Crash, DeviceTarget, Installed, SmokeResult

KINDS = ("flutter", "react-native")
APPLICATION_ID = re.compile(r"""\bapplicationId\s*=?\s*["']([\w.]+)["']""")
NAMESPACE = re.compile(r"""\bnamespace\s*=?\s*["']([\w.]+)["']""")
METRO = "http://localhost:8081/status"
NO_PREBUILD = (
    "this Expo app has no {folder}/ folder: its native code comes from `npx expo prebuild`. "
    "Run it once (the folder stays out of git), then try again"
)


def kind(platforms: list[str] | set[str]) -> str:
    """ "flutter" or "react-native" when the project is a cross-platform app, else ""."""
    return next((k for k in KINDS if k in platforms), "")


def state_dir(root: Path) -> Path:
    key = hashlib.sha1(str(root.resolve()).encode()).hexdigest()[:8]
    return global_state_dir() / "app-device" / f"{root.name}-{key}"


def device_build(cfg: dict[str, Any]) -> str:
    value = str(cfg.get("react_native", {}).get("device_build") or "release")
    return value if value in ("release", "debug") else "release"


def platforms(root: Path, app: str) -> list[str]:
    """The platforms this app can be built for here: its native folders."""
    found = [name for name in ("android", "ios") if (root / name).is_dir()]
    if app == "react-native" and (project := rn_project.load(root)) is not None:
        if project.cng:
            return ["android", "ios"]  # not built yet: install_app says how
        found = [name for name, on in (("android", project.android), ("ios", project.ios)) if on]
    return found


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def android_app_id(root: Path) -> str:
    """The app's id from android/app/build.gradle(.kts): applicationId, else namespace."""
    for name in ("build.gradle.kts", "build.gradle"):
        text = _read(root / "android" / "app" / name)
        if match := APPLICATION_ID.search(text) or NAMESPACE.search(text):
            return match.group(1)
    return ""


def _tail(result: proc.Result) -> str:
    lines = (result.stderr.strip() or result.stdout.strip()).splitlines()
    return lines[-1][:200] if lines else f"exit code {result.returncode}"


def metro_running(url: str = METRO) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=2) as response:  # noqa: S310 (localhost)
            return b"packager-status:running" in response.read(200)
    except (OSError, urllib.error.URLError, ValueError):
        return False


def _newest(paths: list[Path]) -> Path | None:
    found = [p for p in paths if p.exists()]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def _build_lock(root: Path, what: str, wait_for_lock_s: float) -> Any:
    return file_lock(
        global_state_dir() / "locks" / "build.lock",
        f"{what} in {root.name}",
        timeout_s=wait_for_lock_s,
        poll_s=2,
    )


# ---- Android -----------------------------------------------------------------------------


def choose_android(root: Path, cfg: dict[str, Any]) -> tuple[DeviceTarget | None, str]:
    adb = android_device.adb_path(root)
    if adb is None:
        return None, "adb was not found"
    device, why = android_device.choose_device(adb, str(cfg.get("device", {}).get("serial") or ""))
    if device is None:
        return None, why
    lock = android_device.device_lock(device.serial)
    return DeviceTarget("android", device.serial, device.label, lock), ""


def build_android(
    root: Path, app: str, cfg: dict[str, Any], timeout_s: float
) -> tuple[Path | None, str]:
    """Build the APK; returns it, or why there is none. The caller holds the build lock."""
    if app == "flutter":
        sdk = flutter_project.find_sdk(root)
        if sdk is None:
            return None, "Flutter was not found"
        built = proc.run(
            [*sdk.flutter, "build", "apk", "--debug", "--no-pub"],
            cwd=root,
            env=flutter_project.QUIET,
            timeout=timeout_s,
        )
        if not built.ok:
            return None, f"flutter build apk failed ({_tail(built)})"
        apk = _newest([root / "build/app/outputs/flutter-apk/app-debug.apk"])
        return (apk, "") if apk else (None, "the built APK was not found")
    project = rn_project.load(root)
    if project is not None and not project.android:
        return None, NO_PREBUILD.format(folder="android")
    mode = device_build(cfg)
    folder = root / "android"
    wrapper = folder / ("gradlew.bat" if sys.platform == "win32" else "gradlew")
    if not wrapper.is_file():
        return None, "android/gradlew is missing"
    task = f"app:assemble{mode.capitalize()}"
    built = proc.run(
        [str(wrapper), "--console=plain", task],
        cwd=folder,
        env=rn_project.QUIET,
        timeout=timeout_s,
    )
    if not built.ok:
        hint = (
            " (the release build needs its signing set up, or use react_native.device_build debug)"
        )
        return None, f"{task} failed ({_tail(built)}){hint if mode == 'release' else ''}"
    apk = _newest(list((folder / "app/build/outputs/apk" / mode).glob("*.apk")))
    return (apk, "") if apk else (None, "the built APK was not found")


def install_android(
    root: Path,
    app: str,
    cfg: dict[str, Any],
    target: DeviceTarget,
    *,
    timeout_s: float,
    wait_for_lock_s: float = 30 * 60,
) -> Installed:
    """Build the app and install it on the target. The caller holds the target's lock."""
    debug_rn = app == "react-native" and device_build(cfg) == "debug"
    if debug_rn and not metro_running():
        return Installed(
            False,
            "a React Native debug build loads its code from Metro, and Metro is not running: "
            "start it (`npx react-native start` or `npx expo start`), or set "
            "react_native.device_build to release",
        )
    with _build_lock(root, "app build", wait_for_lock_s):
        apk, why = build_android(root, app, cfg, timeout_s)
    if apk is None:
        return Installed(False, why)
    app_id = android_app_id(root)
    if not app_id:
        return Installed(False, "the app's id is unknown (no applicationId in android/app)")
    adb = android_device.adb_path(root) or "adb"
    installed = proc.run([adb, "-s", target.ident, "install", "-r", str(apk)], timeout=300)
    if not installed.ok or "Failure" in installed.stdout:
        return Installed(False, f"adb install failed ({_tail(installed)})")
    if debug_rn:
        proc.run([adb, "-s", target.ident, "reverse", "tcp:8081", "tcp:8081"], timeout=30)
    return Installed(True, f"Installed {app_id} on {target.label}.", app_id)


# ---- iOS ---------------------------------------------------------------------------------


def choose_ios(cfg: dict[str, Any]) -> tuple[DeviceTarget | None, str]:
    if not simulator.on_mac():
        return None, "iOS needs a Mac"
    chosen = simulator.choose(simulator.available(), str(cfg.get("ios", {}).get("simulator") or ""))
    if chosen is None:
        return None, "no iOS simulator is available"
    return DeviceTarget(
        "ios", chosen.udid, chosen.label, ios_device.simulator_lock(chosen.udid)
    ), ""


def _rn_workspace(root: Path) -> Path | None:
    found = sorted((root / "ios").glob("*.xcworkspace"))
    return found[0] if found else None


def build_ios(
    root: Path, app: str, cfg: dict[str, Any], target: DeviceTarget, timeout_s: float
) -> tuple[Path | None, str]:
    """Build the app for the simulator; returns the .app, or why there is none."""
    if app == "flutter":
        sdk = flutter_project.find_sdk(root)
        if sdk is None:
            return None, "Flutter was not found"
        built = proc.run(
            [*sdk.flutter, "build", "ios", "--simulator", "--debug", "--no-pub"],
            cwd=root,
            env=flutter_project.QUIET,
            timeout=timeout_s,
        )
        if not built.ok:
            return None, f"flutter build ios failed ({_tail(built)})"
        found = _newest(list((root / "build/ios/iphonesimulator").glob("*.app")))
        return (found, "") if found else (None, "the built app was not found")
    project = rn_project.load(root)
    if project is not None and not project.ios:
        return None, NO_PREBUILD.format(folder="ios")
    workspace = _rn_workspace(root)
    if workspace is None or not (root / "ios" / "Pods").is_dir():
        return None, "the iOS pods are not installed: run `npx pod-install`"
    configuration = "Debug" if device_build(cfg) == "debug" else "Release"
    derived = state_dir(root) / "DerivedData"
    built = proc.run(
        [
            "xcodebuild",
            "-workspace",
            str(workspace.relative_to(root)),
            "-scheme",
            workspace.stem,
            "-configuration",
            configuration,
            "-destination",
            simulator.destination(target.ident),
            "-derivedDataPath",
            str(derived),
            "build",
        ],
        cwd=root,
        env=rn_project.QUIET,
        timeout=timeout_s,
    )
    if not built.ok:
        return None, f"building the app failed ({_tail(built)})"
    products = derived / "Build" / "Products" / f"{configuration}-iphonesimulator"
    apps = [p for p in products.glob("*.app") if ios_device.read_info(p)]
    named = [p for p in apps if p.stem == workspace.stem]
    found = _newest(named or apps)
    return (found, "") if found else (None, "the built app was not found")


def install_ios(
    root: Path,
    app: str,
    cfg: dict[str, Any],
    target: DeviceTarget,
    *,
    timeout_s: float,
    wait_for_lock_s: float = 30 * 60,
) -> Installed:
    if app == "react-native" and device_build(cfg) == "debug" and not metro_running():
        return Installed(
            False,
            "a React Native debug build loads its code from Metro, and Metro is not running: "
            "start it, or set react_native.device_build to release",
        )
    with _build_lock(root, "app build", wait_for_lock_s):
        built, why = build_ios(root, app, cfg, target, timeout_s)
    if built is None:
        return Installed(False, why)
    info = ios_device.read_info(built) or {}
    bundle_id = str(info.get("CFBundleIdentifier") or "")
    executable = str(info.get("CFBundleExecutable") or built.stem)
    if not ios_device._simctl("bootstatus", target.ident, "-b", timeout=300).ok:
        return Installed(False, f"{target.label} did not start")
    installed = ios_device._simctl("install", target.ident, str(built), timeout=300)
    if not installed.ok:
        return Installed(False, f"could not install the app ({_tail(installed)})")
    return Installed(True, f"Installed {bundle_id} on {target.label}.", bundle_id, executable)


# ---- jobs --------------------------------------------------------------------------------


def choose(root: Path, platform: str, cfg: dict[str, Any]) -> tuple[DeviceTarget | None, str]:
    return choose_android(root, cfg) if platform == "android" else choose_ios(cfg)


def install_app(
    root: Path, app: str, platform: str, cfg: dict[str, Any], target: DeviceTarget, timeout_s: float
) -> Installed:
    install = install_android if platform == "android" else install_ios
    return install(root, app, cfg, target, timeout_s=timeout_s)


def smoke_launch(root: Path, app: str, cfg: dict[str, Any], *, timeout_s: float) -> SmokeResult:
    """Install the app on the first platform that has a device here, open it, wait and
    look for a crash."""
    reasons = []
    for platform in platforms(root, app):
        target, why = choose(root, platform, cfg)
        if target is None:
            reasons.append(f"{platform}: {why}")
            continue
        smoke_on = android_device.smoke_on if platform == "android" else ios_device.smoke_on
        return smoke_on(
            root,
            target,
            cfg,
            lambda t=target, p=platform: install_app(root, app, p, cfg, t, timeout_s),
        )
    why = "; ".join(reasons) or "the app has no android/ or ios/ folder"
    return SmokeResult("SKIPPED", f"Smoke launch skipped: {why}.")


def clock(root: Path, target: DeviceTarget) -> float:
    if target.platform == "android":
        return android_device.clock(root, target.ident)
    return time.time()


def crashes(root: Path, target: DeviceTarget, since: float, installed: Installed) -> list[Crash]:
    if target.platform == "android":
        return android_device.crashes_during(root, target.ident, since, installed.app_id)
    return ios_device.mac_crashes(since, installed.app_id, installed.process)


def capture_points(root: Path, app: str, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Where crash capture starts, for each platform that can be watched here."""
    points: list[dict[str, Any]] = []
    found = platforms(root, app)
    if "android" in found and (app_id := android_app_id(root)):
        adb = android_device.adb_path(root)
        target, _ = choose_android(root, cfg)
        since = android_device.device_epoch(adb, target.ident) if adb and target else None
        if target is not None and since is not None:
            points.append(
                {
                    "platform": "android",
                    "serial": target.ident,
                    "device": target.label,
                    "since": since,
                    "app_id": app_id,
                }
            )
    if "ios" in found and simulator.on_mac():
        project = ios_project.load(root)
        target_ = ios_device.app_target(project) if project is not None else None
        bundle = target_.settings.get("PRODUCT_BUNDLE_IDENTIFIER", "") if target_ else ""
        if target_ is not None and bundle and "$" not in bundle:
            points.append(
                {
                    "platform": "ios",
                    "device": "iOS simulators on this Mac",
                    "since": time.time(),
                    "app_id": bundle,
                    "process": ios_device._product(target_),
                }
            )
    return points
