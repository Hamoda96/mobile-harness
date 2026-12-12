"""`mobile-harness doctor`: is everything wired, installed and safe?"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

from . import config
from .core import snapshot
from .paths import ProjectPaths, find_project_root
from .platforms.android import doctor as android_doctor
from .platforms.detect import detect
from .providers import REGISTRY
from .providers.fallback import Health
from .rules import generator

MARK = {True: "✓", False: "✗", None: "⚠"}


@dataclass
class Line:
    ok: bool | None
    name: str
    detail: str
    fix: str = ""

    def render(self) -> str:
        text = f"{MARK[self.ok]} {self.name}: {self.detail}"
        return text + (f"\n    fix: {self.fix}" if self.fix and self.ok is not True else "")


def _flags_ok(provider_name: str) -> tuple[bool, list[str]]:
    provider = REGISTRY[provider_name]
    missing: list[str] = []
    for sub, flags in provider.required_flags().items():
        text = provider.help_text(*sub.split()) if sub else provider.help_text()
        missing += [flag for flag in flags if not re.search(re.escape(flag) + r"\b", text)]
    return not missing, missing


def global_checks() -> list[Line]:
    lines = [Line(sys.version_info >= (3, 11), "Python", sys.version.split()[0])]
    version = snapshot.git_version()
    lines.append(
        Line(
            version >= (2, 23),
            "git",
            ".".join(map(str, version)) or "not found",
            "Install git 2.23 or newer.",
        )
    )
    cfg = config.load_global()
    allowed = cfg.get("privacy", {}).get("allowed_providers", list(REGISTRY))
    health = Health()
    for name, provider in REGISTRY.items():
        if name not in allowed:
            continue
        version_text = provider.version()
        if version_text is None:
            lines.append(
                Line(
                    None,
                    name,
                    "not installed",
                    f"Install it, or remove {name} from "
                    "your providers with `mobile-harness setup global`.",
                )
            )
            continue
        flags_ok, missing = _flags_ok(name)
        detail = version_text + ("" if flags_ok else f"; missing flags: {', '.join(missing)}")
        lines.append(Line(flags_ok or None, name, detail, f"Update {name} to the latest version."))
        hooked = generator.hook_installed(name)
        hook_fix = "Run: mobile-harness rules sync --hooks"
        if name == "codex" and hooked:
            lines.append(
                Line(
                    None,
                    "codex guard",
                    "installed; Codex runs it only after you trust it once",
                    "Open `codex`, run /hooks and trust the mobile-harness hook.",
                )
            )
        elif name == "agy" and hooked:
            lines.append(
                Line(
                    None,
                    "agy guard",
                    "installed; not verified yet on this version",
                    "Run: mobile-harness doctor --guard-test agy",
                )
            )
        else:
            lines.append(
                Line(hooked, f"{name} guard", "installed" if hooked else "missing", hook_fix)
            )
        until = health.cooling_until(name)
        if until:
            lines.append(
                Line(
                    None,
                    f"{name} limit",
                    f"resting until {until.astimezone():%H:%M} ({health.reason(name)})",
                )
            )
    return lines


def project_checks(start: Path | None = None) -> list[Line]:
    root = find_project_root(start)
    if root is None:
        return [Line(None, "project", "not inside a git repository")]
    paths = ProjectPaths(root)
    lines = [
        Line(paths.config.exists(), "project setup", str(root), "Run: mobile-harness setup project")
    ]
    exclude = snapshot.git_path(root, "info/exclude")
    excluded = exclude.exists() and "/.mobile-harness/" in exclude.read_text(encoding="utf-8")
    lines.append(
        Line(
            excluded,
            "harness folder hidden from git",
            ".git/info/exclude",
            "Run: mobile-harness rules sync",
        )
    )
    agents = root / "AGENTS.md"
    has_block = agents.exists() and generator.BEGIN in agents.read_text(encoding="utf-8")
    lines.append(
        Line(has_block, "Lead instructions", "AGENTS.md", "Run: mobile-harness rules sync")
    )
    detection = detect(root)
    lines.append(
        Line(
            bool(detection.platforms) or None,
            "platforms",
            ", ".join(detection.platforms) or "none detected",
        )
    )
    if "android" in detection.platforms:
        for check in android_doctor.run(root):
            lines.append(Line(check.ok, check.name, check.detail, check.fix))
    cfg = config.effective(config.load_global(), config.load_project(paths))
    problems = config.validate(cfg)
    lines.append(Line(not problems, "config", "valid" if not problems else "; ".join(problems)))
    for note in config.warnings(cfg):
        lines.append(Line(None, "config", note))
    return lines
