"""Android toolchain doctor: JDK, Android SDK, Gradle wrapper and adb.

Gradle is the most common reason an agent "breaks the build" when it did not: the
wrong JDK, a missing SDK path, or no wrapper. Doctor finds those first.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from ... import proc

MIN_JDK = 17


@dataclass
class Check:
    name: str
    ok: bool | None  # None means "works, but look at this"
    detail: str
    fix: str = ""


def _java_major(text: str) -> int | None:
    match = re.search(r"version \"(\d+)(?:\.(\d+))?", text) or re.search(r"\b(\d+)\.\d+\.\d+", text)
    if not match:
        return None
    major = int(match.group(1))
    if major == 1 and match.lastindex and match.group(2):
        return int(match.group(2))  # "1.8.0" means Java 8
    return major


def _sdk_dir(root: Path) -> tuple[Path | None, str]:
    for name in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        value = os.environ.get(name)
        if value:
            return Path(value).expanduser(), name
    local = root / "local.properties"
    if local.exists():
        # Only the sdk.dir line is read; nothing else in this file is looked at or logged.
        for line in local.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.strip().startswith("sdk.dir"):
                value = line.split("=", 1)[1].strip().replace("\\:", ":").replace("\\\\", "\\")
                return Path(value), "local.properties sdk.dir"
    defaults = [Path.home() / "Library/Android/sdk", Path.home() / "Android/Sdk"]
    if sys.platform == "win32":
        defaults.insert(0, Path(os.environ.get("LOCALAPPDATA", "")) / "Android/Sdk")
    for candidate in defaults:
        if candidate.is_dir():
            return candidate, "default location"
    return None, ""


def _studio_jbr() -> Path | None:
    candidates = [
        Path("/Applications/Android Studio.app/Contents/jbr/Contents/Home"),
        Path.home() / "Applications/Android Studio.app/Contents/jbr/Contents/Home",
        Path("/opt/android-studio/jbr"),
        Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Android/Android Studio/jbr",
    ]
    return next((c for c in candidates if (c / "bin").is_dir()), None)


def run(root: Path) -> list[Check]:
    checks: list[Check] = []
    wrapper = root / ("gradlew.bat" if sys.platform == "win32" else "gradlew")
    props = root / "gradle/wrapper/gradle-wrapper.properties"
    if wrapper.exists():
        version = ""
        if props.exists():
            match = re.search(r"gradle-([\d.]+)-", props.read_text(encoding="utf-8"))
            version = f" (Gradle {match.group(1)})" if match else ""
        executable = sys.platform == "win32" or os.access(wrapper, os.X_OK)
        checks.append(
            Check(
                "Gradle wrapper",
                executable,
                f"{wrapper.name} found{version}",
                "" if executable else "Run: chmod +x gradlew",
            )
        )
    else:
        checks.append(
            Check(
                "Gradle wrapper",
                False,
                "No gradlew in the project root.",
                "Restore gradlew and gradle/wrapper from git.",
            )
        )

    java_home = os.environ.get("JAVA_HOME")
    java = str(Path(java_home) / "bin" / "java") if java_home else shutil.which("java")
    jbr = _studio_jbr()
    if java and (java_home is None or Path(java).with_suffix("").exists() or Path(java).exists()):
        out = proc.run([java, "-version"], timeout=30)
        major = _java_major(out.stderr + out.stdout)
        if major is None:
            checks.append(Check("JDK", None, f"Could not read the version of {java}."))
        elif major < MIN_JDK:
            fix = f"Use JDK {MIN_JDK} or newer"
            if jbr:
                fix += f', for example Android Studio\'s: export JAVA_HOME="{jbr}"'
            checks.append(Check("JDK", False, f"Java {major} at {java}", fix))
        else:
            source = "JAVA_HOME" if java_home else "PATH"
            checks.append(Check("JDK", True, f"Java {major} from {source}"))
    else:
        fix = "Install JDK 17+"
        if jbr:
            fix = f'Use Android Studio\'s JDK: export JAVA_HOME="{jbr}"'
        checks.append(Check("JDK", False, "No Java found (JAVA_HOME or PATH).", fix))

    sdk, source = _sdk_dir(root)
    if sdk and sdk.is_dir():
        checks.append(Check("Android SDK", True, f"{sdk} ({source})"))
    else:
        checks.append(
            Check(
                "Android SDK",
                False,
                "Android SDK not found.",
                "Set ANDROID_HOME, or open the project once in Android Studio.",
            )
        )

    adb = shutil.which("adb")
    if not adb and sdk:
        candidate = sdk / "platform-tools" / ("adb.exe" if sys.platform == "win32" else "adb")
        adb = str(candidate) if candidate.exists() else None
    checks.append(
        Check(
            "adb",
            bool(adb) or None,
            adb or "adb not found (only needed for device tests).",
            "" if adb else "Install Android SDK platform-tools.",
        )
    )
    return checks
