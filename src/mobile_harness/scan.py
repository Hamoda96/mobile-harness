"""Scan a project and write what agents should know: .mobile-harness/understanding.md.

Every fact carries a tag: [confirmed] the user chose it, [detected] read from build
files or code, [unsure] a guess to check before relying on it.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from . import architecture, config, conventions
from .architecture import Report
from .paths import ProjectPaths
from .platforms.android import gates
from .platforms.android import project as android_project
from .platforms.android import stack as android_stack
from .platforms.detect import detect
from .platforms.flutter import project as flutter_project
from .platforms.flutter import stack as flutter_stack
from .platforms.ios import project as ios_project
from .platforms.ios import stack as ios_stack
from .platforms.react_native import project as rn_project
from .platforms.react_native import stack as rn_stack
from .sources import Sources

TAGS = (
    "Tags: [confirmed] you chose it; [detected] read from build files or code; "
    "[unsure] a guess, check it before relying on it."
)


def _project_config(root: Path) -> dict[str, Any]:
    paths = ProjectPaths(root)
    return config.load_project(paths) if paths.config.exists() else {}


def architecture_lines(
    reports: dict[str, Report], cfg: dict[str, Any], skipped: set[str] | None = None
) -> list[str]:
    lines = ["", "## Architecture"]
    picks = architecture.chosen(cfg)
    for platform, report in reports.items():
        label = architecture.LABEL[platform]
        pick = picks.get(platform)
        if pick == architecture.EXISTING:
            lines.append(f"- {label}, new code: the project's own pattern [confirmed]")
        elif pick and (profile := architecture.get(platform, pick)):
            lines.append(f"- {label}, new code: {profile.name} [confirmed]")
        elif skipped and platform in skipped:
            lines.append(f"- {label}: follows the Kotlin Multiplatform choice above")
        found_tag = (
            "[detected]"
            if report.status in (architecture.CLEAN, architecture.OTHER)
            else "[unsure]"
        )
        lines.append(f"- {label}, found: {report.found()} {found_tag}")
        lines += [f"  - {note}" for note in report.notes]
        if not pick and report.status != architecture.NEW:
            lines.append(
                "  - New code: not chosen yet. Follow the nearest existing code; "
                "`mobile-harness setup project` asks. [unsure]"
            )
    if len(lines) == 2:
        return []
    return lines


def _android_lines(root: Path, sources: Sources) -> list[str]:
    project = android_project.load(root)
    if project is None:
        return []
    kotlin = sources.main(".kt", ".java")
    layouts = [rel for rel in sources.paths(".xml") if "/res/layout" in f"/{rel}"]
    composables = sum(1 for f in kotlin if "@Composable" in f.text)
    apps = [m.path for m in project.modules.values() if m.is_app]
    lines = [
        "",
        "## Android",
        f"- Modules ({len(project.modules)}): {', '.join(sorted(project.modules))} [detected]",
        f"- App modules: {', '.join(apps) or 'none found'} [detected]",
        f"- UI: {composables} files with @Composable, {len(layouts)} XML layouts"
        + (" (mixed: keep each screen in its current toolkit)" if composables and layouts else "")
        + " [detected]",
    ]
    flavored = [m for m in project.modules.values() if m.flavors]
    if flavored:
        lines.append(
            "- Flavors: "
            + "; ".join(f"{m.path}: {', '.join(m.flavors)}" for m in flavored)
            + " [detected]"
        )
    locales = sorted(
        {
            rel.split("/res/", 1)[1].split("/", 1)[0].removeprefix("values-")
            for rel in sources.paths("strings.xml")
            if "/src/main/res/values-" in f"/{rel}"
        }
    )
    if locales:
        lines.append(f"- Translations: {', '.join(locales)} [detected]")
    lines += [f"- {line} [detected]" for line in gates.describe(gates.find(project))]
    return lines + android_stack.describe(root, project, sources)


def scan(
    root: Path,
    cfg: dict[str, Any] | None = None,
    reports: dict[str, Report] | None = None,
) -> str:
    """Write the understanding file and return its text."""
    cfg = _project_config(root) if cfg is None else cfg
    detection = detect(root)
    sources = Sources(root)
    if reports is None:
        reports = architecture.analyze(root, detection.platforms, sources)
    lines = [
        "# Project understanding",
        "",
        f"Written by `mobile-harness scan` on {date.today().isoformat()}. Agents read this "
        "first; scan again after big changes.",
        TAGS,
        "",
        f"Platforms: {', '.join(detection.platforms) or 'unknown'} [detected]",
    ]
    for platform, evidence in detection.evidence.items():
        lines.append(f"- {platform}: {'; '.join(evidence)}")
    kmp = reports.get("kmp")
    skipped = {"ios"} if kmp and kmp.dominant in ("shared-ui", "shared-logic") else set()
    lines += architecture_lines(reports, cfg, skipped)
    if "android" in detection.platforms:
        lines += _android_lines(root, sources)
    if "ios" in detection.platforms and (ios := ios_project.load(root)) is not None:
        lines += ios_stack.describe(root, ios, sources)
    if "flutter" in detection.platforms and (dart := flutter_project.load(root)) is not None:
        lines += flutter_stack.describe(root, dart, sources)
    if "react-native" in detection.platforms and (rn := rn_project.load(root)) is not None:
        lines += rn_stack.describe(root, rn, sources)
    lines += ["", "## Conventions", *conventions.describe(conventions.detect(root))]
    lines += [
        "",
        "## For agents",
        "- Follow the patterns of the files you touch; old code keeps its own style.",
        "- Ask before adding a library: the project already made its choices above.",
    ]
    text = "\n".join(lines) + "\n"
    paths = ProjectPaths(root).ensure()
    paths.understanding.write_text(text, encoding="utf-8")
    return text
