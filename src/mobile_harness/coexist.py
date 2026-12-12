"""Find other agent setups in a project, so mobile-harness can work next to them.

The main case is the older android-agent-harness kit:

- Its Antigravity hooks (`.agents/hooks.json`) let agy edit files only inside the kit's
  own approved tasks, so an agy agent started by mobile-harness is blocked there.
- When the kit created AGENTS.md or GEMINI.md itself, its updates rewrite the whole file,
  which removes the mobile-harness block (`mobile-harness rules sync` puts it back).

The user decides what to do in `mobile-harness setup project`: keep the kit and leave agy
out of this project, pause the kit's agy hooks (switched off with "enabled": false, and
switched back on by `mobile-harness coexist resume` or `uninstall`), or leave everything.

Rules for other tools (Cursor, Copilot and so on) do not reach our agents; they are only
listed. Project settings that do reach them (Claude Code hooks, MCP servers) are listed
too, so the user knows they also apply to the team.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .paths import ProjectPaths

KIT = "android-agent-harness"
KIT_DIR = ".agents"
KIT_HOOKS = ".agents/hooks.json"
KIT_WHOLE_FILE_MARKERS = (
    "<!-- managed-by: android-agent-harness -->",
    "<!-- managed-by: android-harness-kit -->",
)
KIT_BLOCK_START = "<!-- BEGIN ANDROID-HARNESS MANAGED BLOCK -->"
KIT_BLOCK_END = "<!-- END ANDROID-HARNESS MANAGED BLOCK -->"
KIT_RULE_FILES = ("AGENTS.md", "GEMINI.md")
# Words that show another harness wrote rules into the agent files, when its folder is gone.
OTHER_HARNESS_WORDS = ("agent-harness", "harness-rules", ".harness/", "GIT_POLICY")

OTHER_TOOLS: tuple[tuple[str, str], ...] = (
    (".cursorrules", "Cursor"),
    (".cursor/rules", "Cursor"),
    (".github/copilot-instructions.md", "GitHub Copilot"),
    (".github/instructions", "GitHub Copilot"),
    (".windsurfrules", "Windsurf"),
    (".windsurf/rules", "Windsurf"),
    (".clinerules", "Cline"),
    (".roo/rules", "Roo Code"),
    (".junie/guidelines.md", "Junie"),
    (".continue/rules", "Continue"),
    (".amazonq/rules", "Amazon Q"),
    (".kilocode/rules", "Kilo Code"),
    (".goosehints", "Goose"),
)

KEEP = "keep it, and leave agy out of this project (recommended: nothing of the kit changes)"
PAUSE = "pause the kit's agy hooks (agy can work here; `mobile-harness coexist resume` undoes it)"
LEAVE = "leave everything as it is (agy will be blocked from editing files here)"


@dataclass
class OldKit:
    version: str
    hooks_on: list[str] = field(default_factory=list)  # agy hook groups that are on
    paused: list[str] = field(default_factory=list)  # groups mobile-harness switched off
    hooks_unreadable: bool = False
    rewrites: list[str] = field(default_factory=list)  # files a kit update rewrites whole
    pause_recorded: bool = False  # mobile-harness paused hooks here (they may be on again)


@dataclass
class Found:
    path: str
    what: str


@dataclass
class Coexistence:
    kit: OldKit | None = None
    harness_words: list[str] = field(default_factory=list)  # agent files with other rules
    tools: list[Found] = field(default_factory=list)  # other tools' rule files
    settings: list[Found] = field(default_factory=list)  # settings that reach our agents

    def blocks_agy(self) -> bool:
        return bool(self.kit and (self.kit.hooks_on or self.kit.hooks_unreadable))

    def empty(self) -> bool:
        return not (self.kit or self.harness_words or self.tools or self.settings)


# ---- detection ---------------------------------------------------------------------------


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def is_kit(root: Path) -> bool:
    folder = root / KIT_DIR
    return (folder / "VERSION").is_file() and (
        (folder / "harness.py").is_file() or (folder / "scripts" / "workflow.py").is_file()
    )


def _load_hooks(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object")
    return data


def _groups_on(data: dict[str, Any]) -> list[str]:
    return [
        name
        for name, group in data.items()
        if isinstance(group, dict) and group.get("enabled", True) is not False
    ]


def _record_path(root: Path) -> Path:
    return ProjectPaths(root).dir / "coexist.json"


def _record(root: Path) -> dict[str, Any]:
    path = _record_path(root)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _kit(root: Path) -> OldKit:
    version = _read(root / KIT_DIR / "VERSION").strip().splitlines()
    kit = OldKit(version=(version[0][:40] if version else "unknown"))
    hooks = root / KIT_HOOKS
    if hooks.exists():
        try:
            data = _load_hooks(hooks)
        except (OSError, ValueError):
            kit.hooks_unreadable = True
        else:
            kit.hooks_on = _groups_on(data)
            paused = _record(root).get("paused_groups", [])
            kit.pause_recorded = bool(paused)
            kit.paused = [
                name
                for name in paused
                if isinstance(data.get(name), dict) and data[name].get("enabled") is False
            ]
    for name in KIT_RULE_FILES:
        text = _read(root / name)
        has_block = KIT_BLOCK_START in text and KIT_BLOCK_END in text
        if not has_block and any(marker in text for marker in KIT_WHOLE_FILE_MARKERS):
            kit.rewrites.append(name)
    return kit


def _outside_our_block(text: str) -> str:
    from .rules.generator import BEGIN, END

    if BEGIN in text and END in text:
        return text.split(BEGIN)[0] + text.split(END, 1)[-1]
    return text


def detect(root: Path) -> Coexistence:
    found = Coexistence()
    if is_kit(root):
        found.kit = _kit(root)
    else:
        for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
            outside = _outside_our_block(_read(root / name))
            if any(word in outside for word in OTHER_HARNESS_WORDS):
                found.harness_words.append(name)
        if (root / KIT_HOOKS).is_file():
            found.settings.append(Found(KIT_HOOKS, "Antigravity hooks for this project"))
    for rel, tool in OTHER_TOOLS:
        if (root / rel).exists():
            found.tools.append(Found(rel, tool))
    claude = root / ".claude" / "settings.json"
    if claude.is_file() and '"hooks"' in _read(claude):
        found.settings.append(Found(".claude/settings.json", "Claude Code hooks for this project"))
    if (root / ".mcp.json").is_file():
        found.settings.append(Found(".mcp.json", "MCP servers Claude Code loads in this project"))
    if (root / ".codex" / "config.toml").is_file():
        found.settings.append(Found(".codex/config.toml", "Codex settings for this project"))
    if (root / ".gemini" / "settings.json").is_file():
        found.settings.append(Found(".gemini/settings.json", "Gemini settings for this project"))
    return found


def describe(found: Coexistence) -> list[str]:
    """Plain lines for the setup wizard and `mobile-harness coexist`."""
    lines: list[str] = []
    kit = found.kit
    if kit:
        lines.append(f"Found the older {KIT} kit ({kit.version}).")
        if kit.paused:
            lines.append(f"  Its agy hooks are paused by mobile-harness: {', '.join(kit.paused)}.")
        if kit.hooks_on:
            lines.append(
                f"  Its agy hooks are on ({', '.join(kit.hooks_on)}): agy may edit files only "
                "inside the kit's own approved tasks."
            )
        if kit.hooks_unreadable:
            lines.append(f"  {KIT_HOOKS} could not be read; treat its hooks as on.")
        for name in kit.rewrites:
            lines.append(
                f"  The kit rewrites {name} when it updates, which removes the mobile-harness "
                "block. Run `mobile-harness rules sync` after each kit update."
            )
    for name in found.harness_words:
        lines.append(
            f"{name} has rules from another agent harness. mobile-harness adds its own block "
            "and leaves them alone; check that the two do not contradict each other."
        )
    if found.tools:
        names = ", ".join(f"{f.what} ({f.path})" for f in found.tools)
        lines.append(f"Rules for other tools: {names}. They do not reach mobile-harness agents.")
    for item in found.settings:
        lines.append(f"{item.what} ({item.path}): they apply to mobile-harness agents too.")
    return lines


# ---- pausing the kit's agy hooks -----------------------------------------------------------


def _backup(root: Path) -> Path:
    return ProjectPaths(root).dir / "backups" / "agents-hooks.json"


def _tracked(root: Path, rel: str) -> bool:
    from .core import snapshot

    return snapshot.git(root, "ls-files", "--error-unmatch", "--", rel, check=False).ok


def _hide_local_change(root: Path, rel: str, hide: bool) -> None:
    """Keep git from showing (or committing) our local switch in a tracked file.

    skip-worktree tells git to keep the committed version in commits and snapshots.
    """
    from .core import snapshot

    if _tracked(root, rel):
        flag = "--skip-worktree" if hide else "--no-skip-worktree"
        snapshot.git(root, "update-index", flag, "--", rel, check=False)


def pause_kit_hooks(root: Path) -> list[str]:
    """Switch off the kit's agy hook groups. Returns the groups switched off now.

    Only "enabled" changes; a copy of the file is kept in .mobile-harness/backups/. When
    the file is committed, git is told to ignore this local change, so it never shows up in
    `git status`, a commit or a mobile-harness snapshot.
    """
    path = root / KIT_HOOKS
    data = _load_hooks(path)
    turned_off = _groups_on(data)
    if not turned_off:
        return []
    backup = _backup(root)
    backup.parent.mkdir(parents=True, exist_ok=True)
    if not backup.exists():
        shutil.copy2(path, backup)
    for name in turned_off:
        data[name]["enabled"] = False
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    _hide_local_change(root, KIT_HOOKS, hide=True)
    earlier = [n for n in _record(root).get("paused_groups", []) if isinstance(n, str)]
    record = {
        "paused_groups": sorted(set(earlier) | set(turned_off)),
        "paused_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    _record_path(root).parent.mkdir(parents=True, exist_ok=True)
    _record_path(root).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return turned_off


def resume_kit_hooks(root: Path) -> list[str]:
    """Switch back on only the groups mobile-harness switched off. Returns them."""
    record_path = _record_path(root)
    paused = [n for n in _record(root).get("paused_groups", []) if isinstance(n, str)]
    path = root / KIT_HOOKS
    turned_on: list[str] = []
    if paused and path.exists():
        data = _load_hooks(path)
        for name in paused:
            group = data.get(name)
            if isinstance(group, dict) and group.get("enabled") is False:
                group["enabled"] = True
                turned_on.append(name)
        if turned_on:
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if paused:
        _hide_local_change(root, KIT_HOOKS, hide=False)
    record_path.unlink(missing_ok=True)
    _backup(root).unlink(missing_ok=True)
    return turned_on


def rules_note(found: Coexistence) -> str:
    """Extra text for the Lead's block in AGENTS.md when another harness is here."""
    if not (found.kit or found.harness_words):
        return ""
    name = f"the {KIT} kit" if found.kit else "another agent harness"
    return (
        "\nAnother harness is set up in this project too: "
        f"{name}. Its rules about code, architecture and the platform still apply. Its task "
        "workflow does not: start, approve and close tasks only through `mobile-harness`, never "
        "through the other harness's commands (such as `.agents/harness.py` or `workflow.py`).\n"
    )
