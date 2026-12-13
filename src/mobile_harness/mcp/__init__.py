"""MCP servers for the agent CLIs: one definition, written to each CLI's project config.

Claude Code reads `.mcp.json`, Codex reads `.codex/config.toml` (in projects you trust)
and Antigravity reads `.agents/mcp_config.json`. mobile-harness adds and removes only its
own entries, shows each change as a diff first, keeps a backup, and never touches a
server you defined yourself. See docs/mcp.md.
"""

from __future__ import annotations

import contextlib
import difflib
import json
import re
import shutil
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import config
from ..config import toml_io
from ..core import snapshot
from ..paths import ProjectPaths
from . import connections
from .catalog import BY_NAME, SERVERS, Server, find, for_platforms

__all__ = [
    "BY_NAME",
    "FILES",
    "SERVERS",
    "Change",
    "McpError",
    "Server",
    "apply",
    "describe",
    "doctor_lines",
    "find",
    "for_platforms",
    "harness_server_changes",
    "has_server",
    "lookup",
    "managed",
    "plan",
    "preview",
    "recommended",
    "remove_all",
    "rules_note",
    "servers_in",
    "sign_in_hint",
]

FILES = {
    "claude": Path(".mcp.json"),
    "codex": Path(".codex") / "config.toml",
    "agy": Path(".agents") / "mcp_config.json",
}
BEGIN = "# >>> mobile-harness MCP servers (managed by `mobile-harness mcp`) >>>"
END = "# <<< mobile-harness MCP servers <<<"


class McpError(ValueError):
    """A config file cannot be changed safely; the message says why."""


@dataclass
class Change:
    cli: str
    rel: str  # the file, relative to the project
    old: str
    new: str = ""
    entries: dict[str, Any] = field(default_factory=dict)  # name -> entry now ours
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # yours already, left alone
    tracked: bool = False  # the team keeps this file in git

    def diff(self) -> str:
        lines = difflib.unified_diff(
            self.old.splitlines(keepends=True),
            self.new.splitlines(keepends=True),
            f"a/{self.rel}" if self.old else "/dev/null",
            f"b/{self.rel}" if self.new else "/dev/null",
        )
        return "".join(lines)


def user_connections(cfg: dict[str, Any] | None = None) -> dict[str, connections.Connection]:
    """Your connections (your own servers), from the global config."""
    return connections.load(config.load_global() if cfg is None else cfg)


def lookup(name: str, cfg: dict[str, Any] | None = None) -> Server | None:
    """A catalog server, or one of your connections."""
    found = find(name)
    if found is not None:
        return found
    conn = user_connections(cfg).get(name)
    return conn.server() if conn is not None else None


# ---- what we added -------------------------------------------------------------------------


def _state_path(root: Path) -> Path:
    return ProjectPaths(root).dir / "mcp.json"


def _state(root: Path) -> dict[str, Any]:
    try:
        data = json.loads(_state_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def managed(root: Path) -> dict[str, dict[str, Any]]:
    """cli -> {name: the entry mobile-harness wrote}."""
    added = _state(root).get("added", {})
    return (
        {k: v for k, v in added.items() if isinstance(v, dict)} if isinstance(added, dict) else {}
    )


def _created(root: Path) -> list[str]:
    created = _state(root).get("created", [])
    return [str(c) for c in created] if isinstance(created, list) else []


def _originals(root: Path) -> dict[str, str]:
    """Your files as they were before our first change, to give them back as they were."""
    originals = _state(root).get("originals", {})
    if not isinstance(originals, dict):
        return {}
    return {str(k): v for k, v in originals.items() if isinstance(v, str)}


def _save_state(
    root: Path, added: dict[str, dict[str, Any]], created: list[str], originals: dict[str, str]
) -> None:
    path = _state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    snapshot.ensure_excluded(root)  # .mobile-harness/ never goes to git
    data = {
        "added": {k: v for k, v in added.items() if v},
        "created": sorted(set(created)),
        "originals": originals,
    }
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


# ---- reading each CLI's file --------------------------------------------------------------


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _json(text: str, rel: str) -> dict[str, Any]:
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise McpError(f"{rel} is not valid JSON ({exc}). Fix it first.") from exc
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
        raise McpError(f"{rel} does not have the expected shape (an mcpServers object).")
    return data


def _indent(text: str) -> int | str:
    """The file's own indent, so a change does not reformat it."""
    match = re.search(r"^([ \t]+)\S", text, re.M)
    if not match:
        return 2
    return "\t" if match.group(1).startswith("\t") else len(match.group(1))


def _split_block(text: str) -> tuple[str, str]:
    """(the file without our block, our block's TOML)."""
    if BEGIN not in text:
        return text, ""
    before, _, rest = text.partition(BEGIN)
    block, _, after = rest.partition(END)
    outside = before.rstrip("\n") + ("\n\n" + after.lstrip("\n") if after.strip() else "")
    return (outside.strip("\n") + "\n" if outside.strip() else ""), block


def _toml_servers(text: str, rel: str) -> dict[str, Any]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise McpError(f"{rel} is not valid TOML ({exc}). Fix it first.") from exc
    servers = data.get("mcp_servers", {})
    return servers if isinstance(servers, dict) else {}


def servers_in(root: Path, cli: str) -> dict[str, Any]:
    """Every server in one CLI's project config (ours and yours); {} if unreadable."""
    rel = FILES[cli].as_posix()
    text = _read(root / FILES[cli])
    try:
        if cli == "codex":
            return _toml_servers(text, rel)
        return dict(_json(text, rel).get("mcpServers", {}))
    except McpError:
        return {}


# ---- planning a change ----------------------------------------------------------------------


def _tracked(root: Path, rel: str) -> bool:
    return snapshot.git(root, "ls-files", "--error-unmatch", rel, check=False).ok


def _same_server(server: Server, names: list[str]) -> str | None:
    wanted = {n.lower() for n in server.names()}
    return next((n for n in names if n.lower() in wanted), None)


def plan(root: Path, add: list[Server], remove: list[str], providers: list[str]) -> list[Change]:
    """The change to each allowed CLI's file. Raises McpError when a file is unsafe to edit."""
    ours = managed(root)
    created = _created(root)
    originals = _originals(root)
    changes = []
    for cli in [c for c in FILES if c in providers]:
        rel = FILES[cli].as_posix()
        old = _read(root / FILES[cli])
        mine = dict(ours.get(cli, {}))
        change = Change(cli, rel, old, tracked=bool(old) and _tracked(root, rel))
        if cli == "codex":
            outside, block = _split_block(old)
            yours = _toml_servers(outside, rel)
            current = _toml_servers(block, rel) if block.strip() else {}
            current = {k: v for k, v in current.items() if k not in yours}
        else:
            data = _json(old, rel)
            servers = data.setdefault("mcpServers", {})
            # An entry you changed after we added it is yours from then on.
            yours = {k: v for k, v in servers.items() if k not in mine or v != mine[k]}
            current = {k: v for k, v in servers.items() if k not in yours}
        for server in add:
            have = _same_server(server, list(yours))
            if have is not None:
                change.skipped.append(
                    server.name if have == server.name else f"{server.name} (yours: {have})"
                )
                continue
            entry = server.entry(cli)
            if current.get(server.name) != entry:
                change.added.append(server.name)
            current[server.name] = entry
        for name in remove:
            if name in current:
                del current[name]
                change.removed.append(name)
        change.entries = current
        if cli == "codex":
            block = ""
            if current:
                body = toml_io.dumps({"mcp_servers": current}).strip("\n")
                block = f"{BEGIN}\n{body}\n{END}\n"
            change.new = outside + ("\n" if outside and block else "") + block
            if change.new.strip():
                _toml_servers(change.new, rel)  # never write a file Codex cannot read
        else:
            data["mcpServers"] = {**yours, **current}
            empty = not data["mcpServers"] and set(data) == {"mcpServers"}
            if empty and (not old or rel in created):
                change.new = ""
            elif not current and rel in originals and _same_json(originals[rel], data):
                change.new = originals[rel]  # back to your file, byte for byte
            else:
                text = json.dumps(data, indent=_indent(old), ensure_ascii=False)
                change.new = text + "\n"
        if (change.added or change.removed) and change.new != change.old:
            changes.append(change)
    return changes


def _same_json(text: str, data: dict[str, Any]) -> bool:
    try:
        return bool(json.loads(text) == data)
    except ValueError:
        return False


def apply(root: Path, changes: list[Change]) -> Path | None:
    """Write the changes, after a backup of each file. Returns the backup folder."""
    if not changes:
        return None
    backup = ProjectPaths(root).new_backup("mcp")
    ours = managed(root)
    created = _created(root)
    originals = _originals(root)
    for change in changes:
        path = root / change.rel
        if change.old:
            target = backup / change.rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            if change.rel not in created:
                originals.setdefault(change.rel, change.old)
        elif change.new and change.rel not in created:
            created.append(change.rel)
        if not change.entries:
            originals.pop(change.rel, None)  # nothing of ours is left in it
        if not change.new and change.rel in created:
            path.unlink(missing_ok=True)
            created.remove(change.rel)
            if path.parent != root:
                with contextlib.suppress(OSError):
                    path.parent.rmdir()  # only when we left it empty
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(change.new, encoding="utf-8")
            if change.rel in created and not _tracked(root, change.rel):
                snapshot.ensure_excluded(root, f"/{change.rel}")
        ours[change.cli] = dict(change.entries)
    _save_state(root, ours, created, originals)
    return backup if backup.exists() else None


def remove_all(root: Path) -> list[str]:
    """Take out every server mobile-harness added (for uninstall). Returns the files."""
    names = sorted({name for entries in managed(root).values() for name in entries})
    if not names:
        return []
    try:
        changes = plan(root, [], names, list(FILES))
    except McpError:
        return []
    apply(root, changes)
    return [change.rel for change in changes]


DEVICE_TESTER = "agent-device"  # the server the device tester works through
HARNESS_SERVER = "mobile-harness"  # the harness's own server: it types test account logins
TESTER_SERVERS = (DEVICE_TESTER, HARNESS_SERVER)  # the tester gets their device tools


def claude_agent_tools(root: Path, write: bool, *, device: bool = False) -> list[str]:
    """The MCP tools a Claude team agent may use without asking (--allowedTools).

    `device`: the device tester also gets agent-device's device tools. The guard still
    checks each call: they go through only while its device test runs."""
    from ..guard.mcp_rules import agent_tools

    tools: list[str] = []
    for name in servers_in(root, "claude"):
        server = find(name)
        # Trackers stay with the Lead: it reads the ticket and gives the team its text.
        if server is not None and not server.tracker:
            tools += agent_tools(server, write, name)
            if device and server.name in TESTER_SERVERS:
                tools += [f"mcp__{name}__{tool}" for tool in sorted(server.device_tools)]
    return tools


def has_server(root: Path, cli: str, server: str) -> bool:
    """Whether a CLI's project config has this catalog server (under any of its names)."""
    return any((s := find(name)) is not None and s.name == server for name in servers_in(root, cli))


def harness_server_changes(root: Path) -> list[Change]:
    """Add the harness's own server where agent-device is and it is not yet: the tester logs
    in through it. Raises McpError when a file is unsafe to edit."""
    missing = [cli for cli in device_test_clis(root) if not has_server(root, cli, HARNESS_SERVER)]
    return plan(root, [BY_NAME[HARNESS_SERVER]], [], missing) if missing else []


def device_test_clis(root: Path) -> list[str]:
    """The agent CLIs that have agent-device in this project's MCP config."""
    return [cli for cli in FILES if has_server(root, cli, DEVICE_TESTER)]


def rules_note(root: Path) -> str:
    """A line for AGENTS.md once mobile-harness added MCP servers."""
    names = sorted({name for entries in managed(root).values() for name in entries})
    if not names:
        return ""
    return (
        f"\nMCP servers for this project: {', '.join(names)}. Tools that use a simulator or "
        "a device ask the user first. To try a task's change on a device, run a device test "
        "(`mobile-harness task device-test`) instead of using them yourself.\n"
    )


# ---- what to offer and show ----------------------------------------------------------------


def recommended(root: Path, platforms: list[str], providers: list[str]) -> list[Server]:
    """The core servers for these platforms that can run here and are not configured yet."""
    have = [n for cli in providers if cli in FILES for n in servers_in(root, cli)]
    return [
        s
        for s in for_platforms(platforms)
        if s.tier == "core" and _same_server(s, have) is None and not missing_needs(s)
    ]


def sign_in_hint(server: Server) -> str:
    """How to sign in to a tracker (OAuth): once in each CLI, which keeps the token."""
    if not server.tracker:
        return ""
    return (
        f"Sign in to {server.title} once in each CLI: Claude Code /mcp, "
        f"Codex `codex mcp login {server.name}`, Antigravity /mcp (Authenticate)."
    )


def preview(server: Server) -> list[str]:
    where = server.url or " ".join((server.command, *server.args))
    lines = [
        f"- {server.label}: {server.about}",
        f"    runs: {where}",
        f"    from: {server.source}",
    ]
    if server.notes:
        lines.append(f"    note: {server.notes}")
    return lines


def describe(root: Path, platforms: list[str], providers: list[str]) -> list[str]:
    """What `mobile-harness mcp list` shows."""
    ours = managed(root)
    present = {cli: servers_in(root, cli) for cli in providers if cli in FILES}

    def state(server: Server) -> str:
        added = [c for c in present if server.name in ours.get(c, {})]
        yours = [
            c
            for c, names in present.items()
            if c not in added and _same_server(server, list(names))
        ]
        found = []
        if added:
            found.append(f"added for {', '.join(added)}")
        if yours:
            found.append(f"yours in {', '.join(yours)}")
        problems = missing_needs(server)
        if problems:
            found.append("; ".join(problems))
        return ", ".join(found) if found else "not added"

    lines = []
    for tier, title in (("core", "Recommended"), ("optional", "Optional")):
        group = [s for s in for_platforms(platforms) if s.tier == tier]
        if not group:
            continue
        lines.append(f"{title} for this project:")
        for server in group:
            lines.append(f"  {server.label}: {server.about}")
            lines.append(f"    {state(server)}")
    if not lines:
        lines.append("No MCP servers in the catalog fit this project's platforms yet.")
    lines.append("Ticket trackers (mobile-harness tickets):")
    for server in (s for s in SERVERS if s.tracker):
        lines.append(f"  {server.label}: {server.about}")
        lines.append(f"    {state(server)}")
    own = user_connections()
    if own:
        lines.append("Your connections (mobile-harness connections):")
        for conn in own.values():
            added = [c for c in present if conn.name in ours.get(c, {})]
            lines.append(f"  {conn.name}: {conn.shown()}")
            lines.append(f"    {'added for ' + ', '.join(added) if added else 'not added'}")
    lines.append("")
    lines.append(f"Agent CLIs for this project: {', '.join(providers)}")
    return lines


# ---- doctor -------------------------------------------------------------------------------


def codex_trusted(root: Path, home: Path | None = None) -> bool | None:
    """Whether Codex trusts this project (it reads .codex/config.toml only then)."""
    path = (home or Path.home()) / ".codex" / "config.toml"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    projects = data.get("projects", {})
    if not isinstance(projects, dict):
        return None
    for key in (str(root), str(root.resolve())):
        entry = projects.get(key)
        if isinstance(entry, dict) and "trust_level" in entry:
            return entry["trust_level"] == "trusted"
    return None


def connection_lines(name: str) -> list[tuple[bool | None, str, str]]:
    """Problems of one of your connections that this project uses."""
    conn = user_connections().get(name)
    if conn is None:
        return [
            (
                False,
                f"{name} is not one of your connections any more",
                f"mobile-harness mcp remove {name}",
            )
        ]
    lines: list[tuple[bool | None, str, str]] = []
    for secret in connections.missing_secrets(conn):
        lines.append(
            (
                False,
                f"{name}: the secret {secret} is missing",
                f"mobile-harness connections secret {secret}",
            )
        )
    if conn.needs_launcher and shutil.which(connections.LAUNCHER) is None:
        lines.append(
            (
                False,
                f"{name}: the agent CLIs start it with `mobile-harness mcp run`, but "
                "mobile-harness is not on PATH",
                "Install it with pipx so `mobile-harness` is on PATH",
            )
        )
    return lines


def missing_needs(server: Server) -> list[str]:
    problems = []
    if "mac" in server.needs and sys.platform != "darwin":
        problems.append("it runs only on a Mac")
    if "node" in server.needs and shutil.which("npx") is None:
        problems.append("it needs Node.js (npx)")
    if "xcode" in server.needs and sys.platform == "darwin" and shutil.which("xcrun") is None:
        problems.append("it needs Xcode 26.3 or newer")
    if "dart" in server.needs and shutil.which("dart") is None:
        problems.append("it needs Dart 3.9 or newer (it comes with Flutter)")
    if "maestro" in server.needs:
        from ..platforms import maestro

        if maestro.find() is None:
            problems.append("it needs Maestro")
    return problems


def doctor_lines(
    root: Path, platforms: list[str], providers: list[str]
) -> list[tuple[bool | None, str, str]]:
    """(ok, detail, fix) lines: ok is True, False (a problem) or None (a note)."""
    lines: list[tuple[bool | None, str, str]] = []
    ours = managed(root)
    names = sorted({name for cli, entries in ours.items() if cli in providers for name in entries})
    for name in names:
        lost = [
            FILES[cli].as_posix()
            for cli in providers
            if cli in FILES and name in ours.get(cli, {}) and name not in servers_in(root, cli)
        ]
        if lost:
            lines.append(
                (
                    False,
                    f"{name} is gone from {', '.join(lost)} (did another tool rewrite it?)",
                    f"mobile-harness mcp add {name}",
                )
            )
        server = BY_NAME.get(name)
        problems = missing_needs(server) if server else []
        if problems:
            lines.append((None, f"{name}: {'; '.join(problems)}", ""))
        if server is None:
            lines += connection_lines(name)
    if names:
        clis = [c for c in providers if ours.get(c)]
        lines.append((True, f"added for {', '.join(clis)}: {', '.join(names)}", ""))
    if "codex" in providers and ours.get("codex") and codex_trusted(root) is not True:
        lines.append(
            (
                None,
                "Codex reads .codex/config.toml only in projects you trust",
                "Open codex in this project once and choose to trust it",
            )
        )
    have = {n for cli in providers if cli in FILES for n in servers_in(root, cli)}
    offered = [
        s.name
        for s in for_platforms(platforms)
        if s.tier == "core" and _same_server(s, list(have)) is None and not missing_needs(s)
    ]
    if offered:
        lines.append(
            (None, f"recommended, not added: {', '.join(offered)}", "mobile-harness mcp add")
        )
    return lines
