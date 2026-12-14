"""Write and remove everything mobile-harness adds to agent files.

Our text always sits between markers, so your own content is never touched, and
`mobile-harness rules remove` takes out exactly what we added.
"""

from __future__ import annotations

import json
import shutil
import sys
from importlib import resources
from pathlib import Path
from typing import Any

from .. import architecture, codemap, coexist, mcp, skills, tickets
from ..core import snapshot
from ..paths import ProjectPaths

BEGIN = "<!-- mobile-harness:begin (managed by `mobile-harness rules sync`) -->"
END = "<!-- mobile-harness:end -->"
HOOK_MARK = "mobile_harness guard"
# Antigravity's hooks.json maps a group name to its events, and each group can be
# switched off with "enabled": false. Ours has its own group.
AGY_GROUP = "mobile-harness-guard"

SECRET_READ_RULES = [
    "Read(**/local.properties)",
    "Read(**/keystore.properties)",
    "Read(**/secrets.properties)",
    "Read(**/google-services.json)",
    "Read(**/GoogleService-Info.plist)",
    "Read(**/.env)",
    "Read(**/.env.*)",
    "Read(**/*.jks)",
    "Read(**/*.keystore)",
    "Read(**/*.p12)",
    "Read(**/*.p8)",
    "Read(**/*.pem)",
    "Read(**/*.mobileprovision)",
    "Read(~/.ssh/**)",
    "Read(~/.gradle/gradle.properties)",
]


def template(name: str) -> str:
    return (
        resources.files("mobile_harness.rules")
        .joinpath("templates", f"{name}.md")
        .read_text(encoding="utf-8")
    )


def render(name: str, **values: Any) -> str:
    return template(name).format(**{k: "" if v is None else v for k, v in values.items()})


# ---- managed blocks in Markdown files --------------------------------------------------


def upsert_block(path: Path, body: str) -> bool:
    """Insert or replace our block. Returns True if the file was created."""
    block = f"{BEGIN}\n{body.strip()}\n{END}\n"
    if not path.exists():
        path.write_text(block, encoding="utf-8")
        return True
    text = path.read_text(encoding="utf-8")
    if BEGIN in text and END in text:
        start = text.index(BEGIN)
        end = text.index(END, start) + len(END)
        text = text[:start] + block.rstrip("\n") + text[end:]
    else:
        text = text.rstrip("\n") + ("\n\n" if text.strip() else "") + block
    path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
    return False


def remove_block(path: Path, *, delete_if_empty: bool) -> bool:
    if not path.exists():
        return False
    text = path.read_text(encoding="utf-8")
    if BEGIN not in text:
        return False
    start = text.index(BEGIN)
    end = text.index(END, start) + len(END) if END in text[start:] else len(text)
    text = (text[:start].rstrip("\n") + "\n" + text[end:].lstrip("\n")).strip("\n")
    if not text and delete_if_empty:
        path.unlink()
    else:
        path.write_text(text + "\n" if text else "", encoding="utf-8")
    return True


def _created_record(paths: ProjectPaths) -> Path:
    return paths.dir / "created-files.json"


def sync_project(root: Path, cfg: dict[str, Any]) -> list[str]:
    """Write the Lead's instructions for every CLI. Returns what changed, in plain words."""
    paths = ProjectPaths(root).ensure()
    snapshot.ensure_excluded(root)
    lead = cfg.get("lead", {})
    body = render(
        "lead",
        lead_name=lead.get("name") or "Lead",
        language=lead.get("language_label") or lead.get("language") or "English",
    )
    if shape := architecture.names(cfg):
        body += (
            f"\nArchitecture for new code: {shape}. The team gets its rules; "
            "`mobile-harness architecture` shows them.\n"
        )
    body += coexist.rules_note(coexist.detect(root))
    body += skills.rules_note(root)
    body += mcp.rules_note(root)
    body += tickets.rules_note(cfg)
    body += codemap.rules_note(root, cfg)
    record_path = _created_record(paths)
    created = (
        set(json.loads(record_path.read_text(encoding="utf-8"))) if record_path.exists() else set()
    )
    changes = []
    agents = root / "AGENTS.md"
    if upsert_block(agents, body):
        created.add("AGENTS.md")
        snapshot.ensure_excluded(root, "/AGENTS.md")
    changes.append("AGENTS.md: Lead instructions (Codex and Antigravity read this file)")
    claude = root / "CLAUDE.md"
    existing = claude.read_text(encoding="utf-8") if claude.exists() else ""
    outside_block = (
        existing.split(BEGIN)[0] + existing.split(END)[-1] if BEGIN in existing else existing
    )
    if "@AGENTS.md" not in outside_block:
        if upsert_block(claude, "@AGENTS.md"):
            created.add("CLAUDE.md")
            snapshot.ensure_excluded(root, "/CLAUDE.md")
        changes.append("CLAUDE.md: imports AGENTS.md (Claude Code reads this file)")
    record_path.write_text(json.dumps(sorted(created)), encoding="utf-8")
    return changes


def remove_project(root: Path) -> list[str]:
    paths = ProjectPaths(root)
    record_path = _created_record(paths)
    created = (
        set(json.loads(record_path.read_text(encoding="utf-8"))) if record_path.exists() else set()
    )
    removed = []
    for name in ("AGENTS.md", "CLAUDE.md"):
        if remove_block(root / name, delete_if_empty=name in created):
            removed.append(name)
    return removed


# ---- guard hooks in each CLI's user settings ---------------------------------------


def hook_command(cli: str) -> str:
    return f'"{sys.executable}" -m mobile_harness guard {cli}'


def hook_files(home: Path | None = None) -> dict[str, Path]:
    """Each CLI's user-level hook file (Antigravity: its documented global hooks file)."""
    home = home or Path.home()
    return {
        "claude": home / ".claude" / "settings.json",
        "codex": home / ".codex" / "hooks.json",
        "agy": home / ".gemini" / "config" / "hooks.json",
    }


def hook_file(cli: str, home: Path | None = None, *, config_dir: Path | None = None) -> Path:
    """Hook file for `cli`, or inside a custom `config_dir` (CLAUDE_CONFIG_DIR / CODEX_HOME)."""
    if config_dir is not None:
        if cli == "claude":
            return config_dir / "settings.json"
        if cli == "codex":
            return config_dir / "hooks.json"
    return hook_files(home)[cli]


def _load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return {}
    data = json.loads(text)  # a broken file is left alone: the caller reports the error
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object")
    return data


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = path.with_name(path.name + ".mobile-harness.bak")
    if path.exists() and not backup.exists():
        shutil.copy2(path, backup)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _without_our_hooks(entries: list[Any]) -> list[Any]:
    kept = []
    for entry in entries:
        hooks = entry.get("hooks", []) if isinstance(entry, dict) else []
        if any(HOOK_MARK in str(h.get("command", "")) for h in hooks if isinstance(h, dict)):
            continue
        kept.append(entry)
    return kept


def _our_entry(cli: str) -> dict[str, Any]:
    return {
        "matcher": "*",
        "hooks": [{"type": "command", "command": hook_command(cli), "timeout": 30}],
    }


def _has_our_hook(entries: Any) -> bool:
    return isinstance(entries, list) and len(_without_our_hooks(entries)) != len(entries)


def install_hook(cli: str, home: Path | None = None, *, config_dir: Path | None = None) -> Path:
    path = hook_file(cli, home, config_dir=config_dir)
    data = _load_json(path)
    if cli == "agy":
        data[AGY_GROUP] = {"enabled": True, "PreToolUse": [_our_entry(cli)]}
        _write_json(path, data)
        return path
    hooks = data.setdefault("hooks", {})
    entries = _without_our_hooks(hooks.get("PreToolUse", []))
    entries.append(_our_entry(cli))
    hooks["PreToolUse"] = entries
    if cli == "claude":
        permissions = data.setdefault("permissions", {})
        deny = permissions.setdefault("deny", [])
        for rule in SECRET_READ_RULES:
            if rule not in deny:
                deny.append(rule)
    _write_json(path, data)
    return path


def uninstall_hook(cli: str, home: Path | None = None, *, config_dir: Path | None = None) -> bool:
    path = hook_file(cli, home, config_dir=config_dir)
    if not path.exists():
        return False
    data = _load_json(path)
    if cli == "agy":
        if data.pop(AGY_GROUP, None) is None:
            return False
        _write_json(path, data)
        return True
    hooks = data.get("hooks", {})
    before = len(hooks.get("PreToolUse", []))
    hooks["PreToolUse"] = _without_our_hooks(hooks.get("PreToolUse", []))
    if not hooks["PreToolUse"]:
        hooks.pop("PreToolUse")
    if not hooks:
        data.pop("hooks", None)
    if cli == "claude" and "permissions" in data:
        deny = [r for r in data["permissions"].get("deny", []) if r not in SECRET_READ_RULES]
        data["permissions"]["deny"] = deny
        if not deny:
            data["permissions"].pop("deny")
        if not data["permissions"]:
            data.pop("permissions")
    _write_json(path, data)
    return before != len(hooks.get("PreToolUse", []))


def hook_installed(cli: str, home: Path | None = None, *, config_dir: Path | None = None) -> bool:
    path = hook_file(cli, home, config_dir=config_dir)
    try:
        data = _load_json(path)
    except (OSError, ValueError):
        return False
    if cli == "agy":
        group = data.get(AGY_GROUP)
        return (
            isinstance(group, dict)
            and group.get("enabled", True) is not False
            and _has_our_hook(group.get("PreToolUse"))
        )
    hooks = data.get("hooks")
    return isinstance(hooks, dict) and _has_our_hook(hooks.get("PreToolUse", []))
