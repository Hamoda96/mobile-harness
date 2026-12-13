"""Flutter doctor: the SDK the checks use, the version FVM pins, and fetched packages.

Most "the agent broke the Flutter build" reports are the machine: no SDK on PATH, a
different version than the one the project pins, or packages never fetched.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..android.doctor import Check
from .project import find_sdk, fvm_version, load, package_config, sdk_version


def run(root: Path, cfg: dict[str, Any] | None = None) -> list[Check]:
    project = load(root)
    if project is None:
        return []
    pinned = fvm_version(root)
    sdk = find_sdk(root)
    if sdk is None:
        fix = (
            f"Install FVM, then run: fvm install {pinned}"
            if pinned
            else "Install Flutter: https://docs.flutter.dev/get-started/install"
        )
        return [Check("Flutter", False, "flutter was not found", fix)]
    version = sdk_version(sdk)
    label = f"Flutter {version}" if version else "Flutter"
    checks = [Check("Flutter", True, f"{label} ({sdk.label})")]
    if pinned and version and pinned != version and pinned[:1].isdigit():
        checks.append(
            Check(
                "Flutter version",
                None,
                f"the project pins {pinned} with FVM, but the checks use {version}",
                f"Run: fvm install {pinned} && fvm use {pinned}",
            )
        )
    unfetched = sorted(p.dir or "." for p in project.packages if not package_config(root, p))
    if unfetched:
        shown = ", ".join(unfetched[:5]) + (" ..." if len(unfetched) > 5 else "")
        checks.append(
            Check(
                "Dart packages",
                False if "." in unfetched else None,
                f"not fetched in {shown}",
                "Run: flutter pub get (in each of those folders)",
            )
        )
    else:
        checks.append(Check("Dart packages", True, "fetched"))
    return checks
