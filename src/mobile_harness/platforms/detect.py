"""Detect which mobile platforms a project uses, and show the evidence."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

SKIP_DIRS = {
    ".git",
    "build",
    ".gradle",
    "node_modules",
    "Pods",
    "Carthage",
    ".dart_tool",
    "DerivedData",
    ".idea",
    ".mobile-harness",
    ".expo",
    "vendor",
}
MAX_SOURCE_FILES = 20000


def source_files(
    root: Path, suffixes: tuple[str, ...], limit: int = MAX_SOURCE_FILES
) -> list[Path]:
    """Project files with these endings, in a stable order. Build output, dependencies and
    hidden folders are never entered, so a big node_modules or Pods folder costs nothing."""
    found: list[Path] = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            if name.endswith(suffixes):
                found.append(Path(folder) / name)
                if len(found) >= limit:
                    return found
    return found


@dataclass
class Detection:
    platforms: list[str] = field(default_factory=list)  # android, ios, kmp, flutter, react-native
    evidence: dict[str, list[str]] = field(default_factory=dict)
    expo: bool = False

    def add(self, platform: str, why: str) -> None:
        if platform not in self.platforms:
            self.platforms.append(platform)
        self.evidence.setdefault(platform, []).append(why)


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _walk(root: Path, max_depth: int = 3) -> list[Path]:
    found: list[Path] = []
    stack = [(root, 0)]
    while stack:
        folder, depth = stack.pop()
        try:
            entries = list(folder.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir():
                if entry.name in SKIP_DIRS or entry.name.startswith("."):
                    continue
                if entry.suffix in (".xcodeproj", ".xcworkspace"):
                    found.append(entry)
                    continue
                if depth < max_depth:
                    stack.append((entry, depth + 1))
            else:
                found.append(entry)
    return found


def detect(root: Path) -> Detection:
    result = Detection()
    files = _walk(root)
    names = {path.relative_to(root).as_posix() for path in files}

    pubspec = root / "pubspec.yaml"
    if pubspec.exists() and re.search(r"^\s*flutter:\s*$|sdk:\s*flutter", _read(pubspec), re.M):
        result.add("flutter", "pubspec.yaml depends on the Flutter SDK")

    package = root / "package.json"
    if package.exists():
        try:
            data = json.loads(_read(package))
        except ValueError:
            data = {}
        deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
        if "react-native" in deps or "expo" in deps:
            result.add("react-native", "package.json depends on react-native")
            result.expo = "expo" in deps
            if result.expo:
                result.evidence["react-native"].append("Expo project")

    gradle_files = [p for p in files if p.name in ("build.gradle", "build.gradle.kts")]
    gradle_text = "\n".join(
        line
        for p in gradle_files
        for line in _read(p).splitlines()
        if not re.search(r"\bapply\s*\(?\s*false\b", line)
    )
    settings = [n for n in names if n in ("settings.gradle", "settings.gradle.kts")]
    hybrid = {"flutter", "react-native"} & set(result.platforms)
    project = None
    if settings and not hybrid:
        from .android import project as android_project

        project = android_project.load(root)
    has_kmp = (
        project is not None and any("kmp" in m.plugins for m in project.modules.values())
    ) or bool(
        re.search(
            r"kotlin\(\s*[\"']multiplatform[\"']\s*\)|org\.jetbrains\.kotlin\.multiplatform|"
            r"kotlin\.multiplatform\b|kotlinMultiplatform",
            gradle_text,
        )
    )
    if has_kmp:
        result.add("kmp", "a Gradle module applies the Kotlin Multiplatform plugin")
    has_android = (
        project is not None
        and (
            any(m.is_android for m in project.modules.values())
            or any(
                (m.dir / "src" / src_set / "AndroidManifest.xml").is_file()
                for m in project.modules.values()
                for src_set in ("main", "androidMain")
            )
        )
    ) or bool(
        re.search(
            r"com\.android\.(?:application|library|kotlin\.multiplatform\.library)|"
            r"android\.(?:application|library)\b|androidApplication|androidLibrary",
            gradle_text,
        )
    )
    if not hybrid and settings and has_android:
        result.add("android", f"{settings[0]} with Android Gradle modules")

    xcode = [n for n in names if n.endswith((".xcodeproj", ".xcworkspace"))]
    if not hybrid and xcode:
        result.add("ios", f"Xcode project: {sorted(xcode)[0]}")
    elif not hybrid and "Package.swift" in names and any(n.endswith(".swift") for n in names):
        result.add("ios", "Swift package")
    return result
