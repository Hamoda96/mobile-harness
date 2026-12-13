"""Code intelligence for Claude Code: Anthropic's official language server plugins.

A plugin tells Claude Code how to start a language server; you install the server itself.
With both, Claude sees the errors its edits cause right after each edit, before any build,
and can look up definitions and references by symbol. It is Claude Code only: Codex and
Antigravity have no such plugins. The plugins are installed for this project only
(`--scope local`, in `.claude/settings.local.json`, which is not shared).
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import proc

MARKETPLACE = "claude-plugins-official"
MARKETPLACE_REPO = "anthropics/claude-plugins-official"
LOCAL_SETTINGS = ".claude/settings.local.json"
TIMEOUT_S = 180.0

Runner = Callable[..., proc.Result]


@dataclass(frozen=True)
class LspPlugin:
    name: str  # the plugin in Anthropic's marketplace
    server: str  # the language server it starts, which you install
    language: str
    platforms: tuple[str, ...]
    get_server: str  # how to install the server
    caution: str = ""  # why it is not recommended by default

    @property
    def id(self) -> str:
        return f"{self.name}@{MARKETPLACE}"


PLUGINS: tuple[LspPlugin, ...] = (
    LspPlugin(
        "swift-lsp",
        "sourcekit-lsp",
        "Swift",
        ("ios", "kmp"),
        "it comes with Xcode (or: brew install swift)",
    ),
    LspPlugin(
        "kotlin-lsp",
        "kotlin-lsp",
        "Kotlin",
        ("android", "kmp"),
        "brew install JetBrains/utils/kotlin-lsp",
        caution=(
            "JetBrains' Kotlin server is in Alpha and its Android support is experimental: "
            "it can report errors that are not real, and it uses a lot of memory while it "
            "reads the project."
        ),
    ),
    LspPlugin(
        "typescript-lsp",
        "typescript-language-server",
        "TypeScript and JavaScript",
        ("react-native",),
        "npm install -g typescript-language-server typescript",
    ),
)
BY_NAME = {plugin.name: plugin for plugin in PLUGINS}


def for_platforms(platforms: list[str]) -> list[LspPlugin]:
    return [p for p in PLUGINS if set(p.platforms) & set(platforms)]


def server_found(plugin: LspPlugin) -> bool:
    return shutil.which(plugin.server) is not None


def claude() -> str | None:
    return shutil.which("claude")


def installed(root: Path, runner: Runner | None = None) -> dict[str, dict[str, Any]] | None:
    """The official LSP plugins Claude Code loads in this project, by plugin name.
    None when Claude Code is missing or its list cannot be read."""
    exe = claude()
    if exe is None:
        return None
    out = (runner or proc.run)([exe, "plugin", "list", "--json"], cwd=root, timeout=TIMEOUT_S)
    if not out.ok:
        return None
    try:
        entries = json.loads(out.stdout.strip() or "[]")
    except ValueError:
        return None
    if isinstance(entries, dict):  # `--available` shape
        entries = entries.get("installed", [])
    here = root.resolve()
    found: dict[str, dict[str, Any]] = {}
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict) or entry.get("enabled") is False:
            continue
        name, _, market = str(entry.get("id", "")).partition("@")
        if market != MARKETPLACE or name not in BY_NAME:
            continue
        scope = entry.get("scope")
        where = entry.get("projectPath")
        if scope in ("project", "local") and (not where or Path(where).resolve() != here):
            continue
        found[name] = entry
    return found


def _result(out: proc.Result) -> tuple[bool, str]:
    """Claude Code prints one JSON object on the last line of stdout with --json."""
    lines = out.stdout.strip().splitlines()
    try:
        data = json.loads(lines[-1]) if lines else {}
    except ValueError:
        data = {}
    if isinstance(data, dict) and data.get("outcome"):
        return data["outcome"] == "ok", str(data.get("message") or data["outcome"])
    tail = (out.stderr or out.stdout).strip().splitlines()[-2:]
    return out.ok, " ".join(tail) or ("done" if out.ok else "no output")


def install_argv(plugin: LspPlugin, exe: str = "claude") -> list[str]:
    return [exe, "plugin", "install", plugin.id, "--scope", "local", "--json"]


def remove_argv(plugin: LspPlugin, exe: str = "claude") -> list[str]:
    return [exe, "plugin", "uninstall", plugin.id, "--scope", "local", "--json"]


def add(
    root: Path, plugins: list[LspPlugin], runner: Runner | None = None
) -> dict[str, tuple[bool, str]]:
    """Install plugins for this project only. {name: (ok, message)}

    Claude Code registers its official marketplace the first time you open it in a
    terminal; on a computer where that never happened, it is added once, then retried."""
    exe = claude()
    if exe is None:
        return {p.name: (False, "Claude Code is not installed") for p in plugins}
    run = runner or proc.run
    results: dict[str, tuple[bool, str]] = {}
    for plugin in plugins:
        ok, message = _result(run(install_argv(plugin, exe), cwd=root, timeout=TIMEOUT_S))
        if not ok and MARKETPLACE in message and "not found" in message.lower():
            run(
                [exe, "plugin", "marketplace", "add", MARKETPLACE_REPO], cwd=root, timeout=TIMEOUT_S
            )
            ok, message = _result(run(install_argv(plugin, exe), cwd=root, timeout=TIMEOUT_S))
        results[plugin.name] = (ok, message)
    if any(ok for ok, _ in results.values()):
        # Your own settings file: keep it out of git on this computer.
        from .core import snapshot

        snapshot.ensure_excluded(root, f"/{LOCAL_SETTINGS}")
    return results


def remove(
    root: Path, plugins: list[LspPlugin], runner: Runner | None = None
) -> dict[str, tuple[bool, str]]:
    exe = claude()
    if exe is None:
        return {p.name: (False, "Claude Code is not installed") for p in plugins}
    return {
        p.name: _result((runner or proc.run)(remove_argv(p, exe), cwd=root, timeout=TIMEOUT_S))
        for p in plugins
    }


def benefit(plugin: LspPlugin) -> str:
    return f"Claude sees {plugin.language} errors right after each edit, before a build"


def status(
    root: Path,
    platforms: list[str],
    providers: list[str],
    runner: Runner | None = None,
    *,
    every: bool = False,
) -> list[tuple[bool | None, str, str]]:
    """(ok, detail, fix) lines for `mobile-harness doctor` and `mobile-harness lsp`.
    `every`: also the plugins we do not recommend (the doctor leaves them out)."""
    fitting = for_platforms(platforms)
    if "claude" not in providers or not fitting or claude() is None:
        return []  # the machine checks already say when Claude Code is missing
    found = installed(root, runner)
    if found is None:
        return [(None, "cannot read Claude Code's plugins", "Run: claude plugin list --json")]
    lines: list[tuple[bool | None, str, str]] = []
    for plugin in fitting:
        if plugin.name in found and server_found(plugin):
            lines.append((True, f"{plugin.name}: {benefit(plugin)}", ""))
        elif plugin.name in found:
            lines.append(
                (
                    None,
                    f"{plugin.name} is on, but its server `{plugin.server}` is not installed",
                    plugin.get_server,
                )
            )
        elif every or not plugin.caution:
            caution = f" {plugin.caution}" if plugin.caution else ""
            lines.append(
                (
                    None,
                    f"{plugin.name} is not installed ({benefit(plugin)}).{caution}",
                    f"mobile-harness lsp add {plugin.name}",
                )
            )
    return lines
