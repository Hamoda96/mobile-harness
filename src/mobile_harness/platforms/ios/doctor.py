"""iOS toolchain doctor: Xcode, a simulator, the project file, schemes and tools.

Most "the agent broke the iOS build" reports are the machine: no Xcode selected, no
simulator runtime, or a macro that was never trusted. Doctor finds those first.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

from ... import proc
from ..android.doctor import Check
from . import simulator
from .checks import TOOLS
from .project import load

MIN_XCODE = 16  # xcresulttool's build-results and test-results commands


def xcode_version(text: str) -> tuple[int, ...] | None:
    match = re.search(r"Xcode (\d+(?:\.\d+)*)", text)
    return tuple(int(n) for n in match.group(1).split(".")) if match else None


def run(root: Path, cfg: dict[str, Any] | None = None) -> list[Check]:
    cfg = cfg or {}
    if not simulator.on_mac():
        return [
            Check(
                "iOS",
                None,
                "iOS checks need a Mac with Xcode; on this computer they are skipped.",
            )
        ]
    checks: list[Check] = []
    out = proc.run(["xcodebuild", "-version"], timeout=60)
    version = xcode_version(out.stdout) if out.ok else None
    if version is None:
        checks.append(
            Check(
                "Xcode",
                False,
                "xcodebuild did not run: no Xcode is selected",
                "Install Xcode, then run: sudo xcode-select -s /Applications/Xcode.app",
            )
        )
        return checks
    label = ".".join(str(n) for n in version)
    if version[0] < MIN_XCODE:
        checks.append(
            Check(
                "Xcode",
                None,
                f"Xcode {label}: problems are read from the build log "
                f"(Xcode {MIN_XCODE} or newer gives exact files and lines)",
            )
        )
    else:
        checks.append(Check("Xcode", True, f"Xcode {label}"))
    wanted = str(cfg.get("ios", {}).get("simulator") or "")
    chosen = simulator.choose(simulator.available(), wanted)
    if chosen is None:
        checks.append(
            Check(
                "simulator",
                False,
                f"no iOS simulator{' named ' + wanted if wanted else ''}",
                "Add an iOS simulator runtime in Xcode > Settings > Components.",
            )
        )
    else:
        checks.append(Check("simulator", True, f"checks use {chosen.label}"))
        device_cfg = cfg.get("device", {})
        wanted = [
            name
            for name, key in (("smoke launch", "smoke_launch"), ("crash capture", "crash_capture"))
            if device_cfg.get(key)
        ]
        if wanted:
            checks.append(
                Check(
                    "device (iOS)",
                    True,
                    f"{' and '.join(wanted)} on simulators (an iPhone's crashes are not read yet)",
                )
            )
    project = load(root)
    if project is None:
        return checks
    for problem in project.problems:
        checks.append(Check("Xcode project", False, problem, "Fix it in Xcode, or restore it."))
    if project.generator:
        name, _args, install = TOOLS[project.generator]
        found = shutil.which(project.generator) is not None
        checks.append(
            Check(name, found or False, "installed" if found else "not installed", install)
        )
    scheme_name = str(cfg.get("ios", {}).get("scheme") or "")
    if scheme_name and project.scheme(scheme_name) is None:
        if scheme_name not in project.scheme_names():
            checks.append(
                Check(
                    "scheme",
                    False,
                    f"no scheme named {scheme_name}",
                    "Pick one: mobile-harness config set ios.scheme <name> --scope project",
                )
            )
    elif not project.schemes and project.apps():
        checks.append(
            Check(
                "scheme",
                None,
                f"no shared scheme: checks use Xcode's own scheme for {project.apps()[0].name}",
                "Share a scheme in Xcode (Product > Scheme > Manage Schemes > Shared) "
                "so checks know its tests.",
            )
        )
    if (root / ".swiftlint.yml").exists() and shutil.which("swiftlint") is None:
        checks.append(
            Check("SwiftLint", None, "configured but not installed", "brew install swiftlint")
        )
    if project.targets and not project.synced and not project.generator:
        checks.append(
            Check(
                "Xcode groups",
                None,
                "classic groups: a new file joins a target only when someone adds it in Xcode",
                "In Xcode 16 or newer, right-click a group > Convert to Folder, and new files "
                "join their target by themselves.",
            )
        )
    return checks
