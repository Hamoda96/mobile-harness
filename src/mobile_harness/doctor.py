"""`mobile-harness doctor`: is everything wired, installed and safe?"""

from __future__ import annotations

import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from . import (
    accounts,
    architecture,
    codemap,
    coexist,
    config,
    lsp,
    mcp,
    skills,
    testaccounts,
    tickets,
)
from .core import snapshot
from .guard import seen as guard_seen
from .paths import ProjectPaths, find_project_root
from .platforms import kmp
from .platforms.android import doctor as android_doctor
from .platforms.android import project as android_project
from .platforms.detect import detect
from .platforms.flutter import doctor as flutter_doctor
from .platforms.ios import doctor as ios_doctor
from .platforms.react_native import doctor as rn_doctor
from .providers import REGISTRY
from .providers import profiles as provider_profiles
from .providers.errors import LIMIT_ERRORS, ErrorKind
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


def cooldown_lines(health: Health, name: str) -> list[Line]:
    """Any active cooldown for `name` (default or named profiles), labeled by its real cause."""
    lines: list[Line] = []
    prefix = f"{name}:"
    keys = [k for k in sorted(health.entries()) if k == name or k.startswith(prefix)]
    for key in keys:
        profile = key.split(":", 1)[1] if ":" in key else ""
        until = health.cooling_until(name, profile=profile)
        if until is None:
            continue
        reason = health.reason(name, profile=profile) or "error"
        detail = health.detail(name, profile=profile)
        model = health.model(name, profile=profile)
        who = f"{name} ({profile})" if profile else name
        when = f"{until.astimezone():%H:%M}"
        reset_cmd = f"mobile-harness providers reset {name}"
        if reason in LIMIT_ERRORS:
            lines.append(
                Line(
                    None,
                    f"{who} limit",
                    f"resting until {when} ({reason})",
                    f"If the limit already reset: {reset_cmd}",
                )
            )
        elif reason == ErrorKind.MODEL_NOT_FOUND:
            if model and detail:
                extra = f" ({model}: {detail})"
            elif detail or model:
                extra = f" ({detail or model})"
            else:
                extra = ""
            lines.append(
                Line(
                    None,
                    f"{who} model",
                    f"model not available{extra}; paused until {when}",
                    f"Check `mobile-harness models` or update {name}, then run: {reset_cmd}",
                )
            )
        elif reason == ErrorKind.AUTH:
            extra = f": {detail}" if detail else ""
            lines.append(
                Line(
                    None,
                    f"{who} auth",
                    f"sign-in failed{extra}; paused until {when}",
                    f"Sign in again, then run: {reset_cmd}",
                )
            )
        else:
            extra = f": {detail}" if detail else ""
            lines.append(
                Line(
                    None,
                    f"{who} status",
                    f"paused until {when} ({reason}{extra})",
                    f"Run: {reset_cmd}",
                )
            )
    return lines


# What to do when a CLI has the hook on disk but has never called it.
GUARD_UNSEEN = {
    "claude": "Open `claude` in a project once; it runs the hook on its first tool call.",
    "codex": "Open `codex`, run /hooks and trust the mobile-harness hook. Then use Codex once.",
    "agy": "In a project, ask agy to read local.properties. The guard should block it.",
}


def guard_line(name: str, hooked: bool) -> Line:
    """The guard of one CLI: missing, on disk but never run, or seen running."""
    if not hooked:
        return Line(False, f"{name} guard", "missing", "Run: mobile-harness rules sync --hooks")
    when = guard_seen.last(name)
    if when is None:
        return Line(
            None,
            f"{name} guard",
            f"installed, but {name} has not run it yet",
            GUARD_UNSEEN.get(name, ""),
        )
    return Line(True, f"{name} guard", f"installed; {name} last ran it {guard_seen.age(when)}")


def summary(lines: list[Line]) -> str:
    """The last line of `doctor`: problems and warnings are both counted."""
    failed = sum(1 for line in lines if line.ok is False)
    warned = sum(1 for line in lines if line.ok is None)
    if not failed and not warned:
        return "All good."
    parts = []
    if failed:
        parts.append(f"{failed} problem(s)")
    if warned:
        parts.append(f"{warned} warning(s)")
    tail = "" if failed else " Nothing is broken; each warning says how to clear it."
    return ", ".join(parts) + "." + tail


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
    lines += [Line(ok, "account", detail, fix) for ok, detail, fix in accounts.global_lines(cfg)]
    lines += connection_checks(cfg)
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
        lines.append(guard_line(name, hooked))
        if name == "agy":
            lines += agy_quota_lines(provider)
        for ok, detail, fix in provider_profiles.global_lines(cfg, name, exe=provider.executable()):
            head, sep, rest = detail.partition(": ")
            lines.append(Line(ok, head if sep else name, rest if sep else detail, fix))
        lines += cooldown_lines(health, name)
    return lines


def connection_checks(cfg: dict) -> list[Line]:
    """Your connections: are their secrets in the store, and can the CLIs start them?"""
    from . import credstore
    from .mcp import connections

    own = connections.load(cfg)
    if not own:
        return []
    lines = []
    for conn in own.values():
        missing = connections.missing_secrets(conn)
        if missing:
            lines.append(
                Line(
                    False,
                    "connection",
                    f"{conn.name}: {', '.join(missing)} not in {credstore.describe()}",
                    f"mobile-harness connections secret {missing[0]}",
                )
            )
        else:
            lines.append(Line(True, "connection", f"{conn.name}: {conn.shown()}"))
    if any(c.needs_launcher for c in own.values()) and not shutil.which(connections.LAUNCHER):
        lines.append(
            Line(
                False,
                "connection",
                "the agent CLIs start your connections with `mobile-harness mcp run`, but "
                "`mobile-harness` is not on PATH",
                "Install mobile-harness with pipx",
            )
        )
    return lines


def agy_quota_lines(provider: object) -> list[Line]:
    """The agy quota per model group, from `agy usage --json` (agy 1.5.22 and later)."""
    usage = getattr(provider, "usage", None)
    buckets = usage() if callable(usage) else None
    if not buckets:
        return [
            Line(
                None,
                "agy quota",
                "unknown: `agy usage` needs agy 1.5.22 or later and a Google sign-in",
                "Run: agy update",
            )
        ]
    groups: dict[str, list[str]] = {}
    empty = False
    for bucket in buckets:
        text = f"{bucket.window or 'limit'} {round(bucket.remaining * 100)}%"
        if bucket.empty:
            empty = True
            if bucket.reset_at:
                text += f" until {bucket.reset_at.astimezone():%a %H:%M}"
        groups.setdefault(bucket.group, []).append(text)
    detail = "; ".join(f"{group} {', '.join(parts)}" for group, parts in groups.items())
    return [Line(None if empty else True, "agy quota", detail + " left")]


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
    if {"android", "kmp"} & set(detection.platforms):
        for check in android_doctor.run(root):
            lines.append(Line(check.ok, check.name, check.detail, check.fix))
    if "kmp" in detection.platforms:
        lines += kmp_checks(root)
    cfg = config.effective(config.load_global(), config.load_project(paths))
    if "ios" in detection.platforms:
        for check in ios_doctor.run(root, cfg):
            lines.append(Line(check.ok, check.name, check.detail, check.fix))
    if "flutter" in detection.platforms:
        for check in flutter_doctor.run(root, cfg):
            lines.append(Line(check.ok, check.name, check.detail, check.fix))
    if "react-native" in detection.platforms:
        for check in rn_doctor.run(root, cfg):
            lines.append(Line(check.ok, check.name, check.detail, check.fix))
    problems = config.validate(cfg)
    lines.append(Line(not problems, "config", "valid" if not problems else "; ".join(problems)))
    for note in config.warnings(cfg):
        lines.append(Line(None, "config", note))
    if paths.config.exists():
        lines += architecture_checks(detection.platforms, cfg)
        platforms = skills.platform_list(cfg, root)
        lines += [
            Line(ok, "skills", detail, fix)
            for ok, detail, fix in skills.doctor_lines(root, platforms)
        ]
        providers = list(cfg.get("privacy", {}).get("allowed_providers", []))
        lines += [
            Line(ok, "mcp", detail, fix)
            for ok, detail, fix in mcp.doctor_lines(root, platforms, providers)
        ]
        lines += [
            Line(ok, "test accounts", detail, fix) for ok, detail, fix in testaccounts.status(root)
        ]
        lines += [
            Line(ok, "code map", detail, fix) for ok, detail, fix in codemap.status(root, cfg)
        ]
        lines += [
            Line(ok, "language server", detail, fix)
            for ok, detail, fix in lsp.status(root, platforms, providers)
        ]
    lines += [
        Line(ok, "account", detail, fix) for ok, detail, fix in accounts.doctor_lines(root, cfg)
    ]
    for ok, detail, fix in provider_profiles.project_lines(cfg):
        head, sep, rest = detail.partition(": ")
        lines.append(Line(ok, head if sep else "profile", rest if sep else detail, fix))
    lines += [
        Line(ok, "tickets", detail, fix) for ok, detail, fix in tickets.doctor_lines(root, cfg)
    ]
    if "android" in detection.platforms:
        lines += device_checks(root, cfg)
    lines += device_test_checks(root, cfg)
    lines += coexistence_checks(root, cfg)
    return lines


def kmp_checks(root: Path, host: kmp.Host | None = None) -> list[Line]:
    """The shared modules, their targets, and what this computer cannot build."""
    project = android_project.load(root)
    modules = [] if project is None else [m for m in project.modules.values() if m.kmp_targets]
    if not modules:
        return [Line(None, "Kotlin Multiplatform", "no shared module with targets was found")]
    host = host or kmp.Host.here()
    shown = "; ".join(
        f"{m.path} ({', '.join(t.name for t in m.kmp_targets)})"
        for m in sorted(modules, key=lambda m: m.path)
    )
    lines = [Line(True, "Kotlin Multiplatform", shown)]
    apple = any(t.family == "apple" for m in modules for t in m.kmp_targets)
    if apple and not host.mac:
        lines.append(
            Line(
                None,
                "Kotlin Multiplatform",
                "Apple targets compile only on a Mac: here the checks compile the other "
                "targets, and the report says which were not compiled",
            )
        )
    if apple and kmp.xcode_uses_kotlin(root):
        lines.append(
            Line(
                True,
                "Kotlin Multiplatform",
                "the Xcode app builds the shared framework, so a change that reaches Apple "
                "targets builds the app too",
            )
        )
    return lines


def device_checks(root: Path, cfg: dict) -> list[Line]:
    """Only when the smoke launch or crash capture is on: is a device ready?"""
    device_cfg = cfg.get("device", {})
    wanted = [
        name
        for name, key in (("smoke launch", "smoke_launch"), ("crash capture", "crash_capture"))
        if device_cfg.get(key)
    ]
    if not wanted:
        return []
    from .platforms.android import device as android_device

    adb = android_device.adb_path(root)
    if adb is None:
        return [Line(False, "device", "adb not found", "Install Android SDK platform-tools.")]
    found, why = android_device.choose_device(adb, str(device_cfg.get("serial") or ""))
    label = " and ".join(wanted)
    if found is None:
        return [
            Line(None, "device", f"{why}; {label} will be skipped until one is", "Connect one.")
        ]
    return [Line(True, "device", f"{found.label} ({found.serial}) for {label}")]


def device_test_checks(root: Path, cfg: dict) -> list[Line]:
    """Who tries a finished change on a device, and whether an agent can."""
    tester = cfg.get("device", {}).get("tester", "user")
    clis = mcp.device_test_clis(root)
    if tester == "agent" and not clis:
        return [
            Line(
                False,
                "device test",
                "device.tester is agent, but agent-device is not set up",
                "mobile-harness mcp add agent-device",
            )
        ]
    if not clis:
        return []
    who = (
        "an agent, after each change"
        if tester == "agent"
        else "you; an agent only when you ask for it"
    )
    return [Line(True, "device test", f"{who} (agent-device for {', '.join(clis)})")]


def architecture_checks(platforms: list[str], cfg: dict) -> list[Line]:
    """Whether new code has a chosen architecture on each platform."""
    picks = architecture.chosen(cfg)
    shared_ui = picks.get("kmp") in ("shared-ui", "shared-logic")
    lines = []
    for platform in platforms:
        if not architecture.for_platform(platform) or (platform == "ios" and shared_ui):
            continue
        label = architecture.LABEL[platform]
        pick = picks.get(platform)
        if pick:
            profile = architecture.get(platform, pick)
            name = profile.name if profile else "the project's own pattern"
            lines.append(Line(True, f"architecture ({label})", name))
        else:
            lines.append(
                Line(
                    None,
                    f"architecture ({label})",
                    "not chosen: agents copy the nearest existing code",
                    "Run: mobile-harness setup project",
                )
            )
    return lines


def _agy_used(cfg: dict) -> bool:
    if "agy" not in cfg.get("privacy", {}).get("allowed_providers", list(REGISTRY)):
        return False
    roles = cfg.get("roles", {})
    return any("agy" in roles.get(role, {}).get("providers", []) for role in roles)


def coexistence_checks(root: Path, cfg: dict) -> list[Line]:
    found = coexist.detect(root)
    lines: list[Line] = []
    kit = found.kit
    if kit:
        name = f"{coexist.KIT} {kit.version}"
        if found.blocks_agy() and _agy_used(cfg):
            again = " again (a kit update can do this)" if kit.pause_recorded else ""
            lines.append(
                Line(
                    False,
                    "old harness",
                    f"{name}: its agy hooks are on{again}, so agy cannot edit files here",
                    "Run: mobile-harness coexist pause (it needs the agy guard: mobile-harness "
                    "rules sync --hooks), or leave agy out with: mobile-harness setup project",
                )
            )
        elif kit.paused:
            lines.append(Line(True, "old harness", f"{name}: its agy hooks are paused"))
        else:
            lines.append(Line(True, "old harness", f"{name}: agy is not used in this project"))
        for rewritten in kit.rewrites:
            lines.append(
                Line(
                    None,
                    rewritten,
                    "the old harness rewrites this file when it updates",
                    "After each update of the old harness, run: mobile-harness rules sync",
                )
            )
    for rules_file in found.harness_words:
        lines.append(
            Line(
                None,
                rules_file,
                "has rules from another agent harness",
                "Check that they do not contradict the mobile-harness block.",
            )
        )
    return lines
