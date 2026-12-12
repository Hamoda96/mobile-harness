"""Scan a project once and write what agents should know: .mobile-harness/understanding.md."""

from __future__ import annotations

import re
from pathlib import Path

from .paths import ProjectPaths
from .platforms.android import project as android_project
from .platforms.detect import SKIP_DIRS, detect

MAX_FILES = 20000
MVI_PATTERN = (
    r"sealed (?:interface|class) \w*(?:Intent|Event|Action)\b|\breduce\(|"
    r"\b(?:Intent|UiEvent|Action)\b.*sealed"
)


def _source_files(root: Path, suffixes: tuple[str, ...]) -> list[Path]:
    found: list[Path] = []
    for path in root.rglob("*"):
        if len(found) >= MAX_FILES:
            break
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix in suffixes and path.is_file():
            found.append(path)
    return found


def _count(files: list[Path], pattern: str) -> int:
    regex = re.compile(pattern)
    total = 0
    for path in files:
        try:
            if regex.search(path.read_text(encoding="utf-8", errors="ignore")):
                total += 1
        except OSError:
            continue
    return total


def scan(root: Path) -> str:
    detection = detect(root)
    lines = [
        "# Project understanding",
        "",
        "Written by `mobile-harness scan`. Agents read this first; rescan after big changes.",
        "",
    ]
    lines.append(f"Platforms: {', '.join(detection.platforms) or 'unknown'}")
    for platform, evidence in detection.evidence.items():
        lines.append(f"- {platform}: {'; '.join(evidence)}")
    android = android_project.load(root) if "android" in detection.platforms else None
    if android:
        kotlin = _source_files(root, (".kt", ".java"))
        layouts = [p for p in _source_files(root, (".xml",)) if "/res/layout" in p.as_posix()]
        composables = _count(kotlin, r"@Composable")
        viewmodels = _count(kotlin, r"\bViewModel\(\)|: ViewModel\b|AndroidViewModel")
        mvi = _count(kotlin, MVI_PATTERN)
        apps = [m.path for m in android.modules.values() if m.is_app]
        lines += [
            "",
            "## Android",
            f"Modules ({len(android.modules)}): {', '.join(sorted(android.modules))}",
            f"App modules: {', '.join(apps) or 'none found'}",
            f"Uses: {', '.join(sorted(android.uses)) or 'nothing detected'}",
            f"UI: {composables} files with @Composable, {len(layouts)} XML layouts"
            + (
                " (mixed: keep each screen in its current toolkit)"
                if composables and layouts
                else ""
            ),
            f"Presentation: {viewmodels} ViewModel files; "
            f"{mvi} files with MVI-style intents or reducers",
        ]
        flavored = [m for m in android.modules.values() if m.flavors]
        if flavored:
            lines.append(
                "Flavors: " + "; ".join(f"{m.path}: {', '.join(m.flavors)}" for m in flavored)
            )
        res_locales = sorted(
            {
                p.parent.name
                for p in root.glob("**/src/main/res/values-*/strings.xml")
                if not any(part in SKIP_DIRS for part in p.parts)
            }
        )
        if res_locales:
            lines.append(f"Translations: {', '.join(res_locales)}")
    lines += [
        "",
        "## Conventions for agents",
        "- Follow the patterns of the files you touch; legacy code keeps its own style.",
        "- Ask before adding a library: the project already has its choices above.",
    ]
    text = "\n".join(lines) + "\n"
    paths = ProjectPaths(root).ensure()
    paths.understanding.write_text(text, encoding="utf-8")
    return text
