"""Unified interactive hub and direct switcher for `harness connect` and `harness <service>`.

Brings AI CLI profiles, GitHub accounts + MCPs, and all saved/catalog MCP connections
into one simple interface:
  - `harness connect` — overview of everything connected + interactive menu
  - `harness <service>` (e.g. `harness linear`, `harness github`, `harness sentry`)
  - `harness <service> <variant|on|off>` — direct project switch
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import accounts, config, credstore
from ..config import toml_io
from ..config.schema import PROVIDERS, deep_merge
from ..core.tasks import TaskStore
from ..paths import ProjectPaths
from ..providers import manage as provider_manage
from ..providers import profiles as provider_profiles
from ..rules import generator
from ..setup.prompts import Prompter
from . import (
    FILES,
    McpError,
    apply,
    catalog,
    client,
    connections,
    lookup,
    managed,
    plan,
    servers_in,
)

KNOWN_FAMILIES = ("linear", "github", "sentry", "notion", "atlassian", "zoho", "figma", "gmail")
FAMILY_ALIASES = {
    "jira": "atlassian",
    "confluence": "atlassian",
    "asc": "app-store-connect",
    "play": "google-play",
    "expo": "expo-mcp",
    "kotlin": "kotlinlang",
}
DEFAULT_URLS = {
    "linear": "https://mcp.linear.app/mcp",
    "sentry": "https://mcp.sentry.dev/mcp",
    "notion": "https://mcp.notion.com/mcp",
    "atlassian": "https://mcp.atlassian.com/v2/mcp",
    "expo-mcp": "https://mcp.expo.dev/mcp",
}
FAMILY_TRACKER_TOOL = {
    "linear": "linear",
    "atlassian": "jira",
    "zoho": "zoho",
    "github": "github",
}
URL_FAMILIES = (
    ("mcp.linear.app", "linear"),
    ("mcp.sentry.dev", "sentry"),
    ("mcp.notion.com", "notion"),
    ("mcp.atlassian.com", "atlassian"),
    (".zohomcp.com", "zoho"),
    ("mcp.expo.dev", "expo-mcp"),
    ("mcp.kotlinlang.org", "kotlinlang"),
)


def family_of(name: str, url: str = "") -> str:
    """Group a connection or catalog server under its service family."""
    low = name.strip().lower()
    low_url = url.strip().lower()
    for needle, fam in URL_FAMILIES:
        if needle in low_url:
            return fam
    if low in FAMILY_ALIASES:
        return FAMILY_ALIASES[low]
    for fam in KNOWN_FAMILIES:
        if low == fam or low.startswith((f"{fam}-", f"{fam}_")):
            return fam
    if low.startswith(("jira-", "jira_")):
        return "atlassian"
    return low


def _project_context(
    root: Path | None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], bool, list[str]]:
    """Return (global_cfg, project_raw, effective_cfg, has_project, allowed_providers)."""
    global_cfg = config.load_global()
    paths = ProjectPaths(root) if root is not None else None
    has_project = bool(paths and paths.config.exists())
    project_raw = toml_io.load(paths.config) if has_project and paths else {}
    effective_cfg = config.effective(global_cfg, project_raw)
    providers = list(effective_cfg.get("privacy", {}).get("allowed_providers", list(PROVIDERS)))
    return global_cfg, project_raw, effective_cfg, has_project, providers


def _project_servers(
    root: Path | None, providers: list[str]
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Return (managed_clis_by_server, user_clis_by_server) for the project."""
    if root is None:
        return {}, {}
    ours = managed(root)
    managed_map: dict[str, list[str]] = {}
    user_map: dict[str, list[str]] = {}
    for cli in [c for c in FILES if c in providers]:
        ours_cli = ours.get(cli, {})
        for name in servers_in(root, cli):
            if name in ours_cli:
                managed_map.setdefault(name, []).append(cli)
            else:
                user_map.setdefault(name, []).append(cli)
    return managed_map, user_map


def _url_for(name: str, saved: dict[str, connections.Connection]) -> str:
    if name in saved:
        return saved[name].url
    srv = catalog.find(name)
    return srv.url if srv is not None else ""


def _all_families(
    global_cfg: dict[str, Any], root: Path | None, providers: list[str]
) -> dict[str, list[str]]:
    """Map service family -> ordered unique list of saved/active server names."""
    saved = connections.load(global_cfg)
    managed_map, user_map = _project_servers(root, providers)
    families: dict[str, list[str]] = {}
    for name, conn in saved.items():
        fam = family_of(name, conn.url)
        families.setdefault(fam, []).append(name)
    for name in sorted(set(managed_map) | set(user_map)):
        if name == "mobile-harness":
            continue
        fam = family_of(name, _url_for(name, saved))
        if name not in families.get(fam, []):
            families.setdefault(fam, []).append(name)
    return families


def resolve_service(
    query: str,
    global_cfg: dict[str, Any] | None = None,
    root: Path | None = None,
) -> tuple[str, str] | None:
    """Resolve a user word to ('provider', p), ('github', 'github'), or ('service', family)."""
    low = query.strip().lower()
    if not low:
        return None
    if low in PROVIDERS:
        return ("provider", low)
    if low == "github":
        return ("github", "github")
    if low in FAMILY_ALIASES:
        return ("service", FAMILY_ALIASES[low])

    gcfg = config.load_global() if global_cfg is None else global_cfg
    saved = connections.load(gcfg)
    for name, conn in saved.items():
        if name.lower() == low:
            fam = family_of(name, conn.url)
            return ("github", "github") if fam == "github" else ("service", fam)
    for name, conn in saved.items():
        fam = family_of(name, conn.url)
        if fam == low:
            return ("github", "github") if fam == "github" else ("service", fam)
    if root is not None:
        _, _, _, _, providers = _project_context(root)
        fams = _all_families(gcfg, root, providers)
        if low in fams:
            return ("github", "github") if low == "github" else ("service", low)
        for fam, names in fams.items():
            if any(n.lower() == low for n in names):
                return ("github", "github") if fam == "github" else ("service", fam)
    if low in KNOWN_FAMILIES:
        return ("service", low)
    srv = catalog.find(low)
    if srv is not None:
        fam = family_of(srv.name, srv.url)
        return ("github", "github") if fam == "github" else ("service", fam)
    return None


def matches_service(word: str, root: Path | None = None) -> bool:
    """True if `harness <word>` should route to the connect hub / service switcher."""
    return resolve_service(word, root=root) is not None


def _is_oauth_remote(conn: connections.Connection | None, srv: catalog.Server | None) -> bool:
    if conn is not None:
        return conn.transport == "http" and not conn.headers and not conn.secrets
    if srv is not None:
        return bool(srv.url) and not srv.headers and not srv.read_only
    return False


def _oauth_hint(name: str) -> str:
    return (
        f"Sign in once in each CLI: Claude Code /mcp, "
        f"Codex `codex mcp login {name}`, Antigravity /mcp (Authenticate)."
    )


def _active_in_family(
    family: str,
    saved: dict[str, connections.Connection],
    managed_map: dict[str, list[str]],
    user_map: dict[str, list[str]],
) -> tuple[list[str], list[str]]:
    """Return (managed_active_names, user_defined_active_names) belonging to `family`."""
    ours = sorted(n for n in managed_map if family_of(n, _url_for(n, saved)) == family)
    yours = sorted(
        n for n in user_map if n not in managed_map and family_of(n, _url_for(n, saved)) == family
    )
    return ours, yours


def _match_variant(family: str, target: str, candidates: list[str]) -> tuple[str | None, list[str]]:
    """Match a target like 'shipblu' or 'linear-shipblu' against family candidates."""
    low = target.strip().lower()
    for name in candidates:
        if name.lower() == low:
            return name, [name]
    prefixed = [
        name for name in candidates if name.lower() in (f"{family}-{low}", f"{family}_{low}")
    ]
    if len(prefixed) == 1:
        return prefixed[0], prefixed
    suffixes = [name for name in candidates if name.lower().endswith((f"-{low}", f"_{low}"))]
    if len(suffixes) == 1:
        return suffixes[0], suffixes
    if len(suffixes) > 1:
        return None, suffixes
    return None, []


def _ensure_not_running(root: Path, say: Callable[[str], None]) -> tuple[bool, str | None]:
    task_id, running = provider_manage._active_task_state(root)
    if running:
        say(
            f"The team is actively running on task {task_id}. Wait for it to finish before "
            "changing project connections."
        )
        return False, task_id
    return True, task_id


def _sync_tickets_and_rules(
    root: Path,
    family: str,
    removed: list[str],
    added: str | None,
    say: Callable[[str], None],
) -> None:
    """Keep `[tickets].server` and `AGENTS.md` aligned when switching a ticket tracker."""
    paths = ProjectPaths(root)
    if not paths.config.exists():
        return
    global_cfg = config.load_global()
    raw = toml_io.load(paths.config)
    tickets_cfg = dict(raw.get("tickets", {})) if isinstance(raw.get("tickets"), dict) else {}
    tool = str(tickets_cfg.get("tool", "") or "")
    old_server = str(tickets_cfg.get("server", "") or "")
    tracker_tool = FAMILY_TRACKER_TOOL.get(family, "")
    updated_tickets = False
    if tracker_tool and (tool == tracker_tool or old_server in removed):
        if added and old_server != added:
            tickets_cfg["server"] = added
            raw["tickets"] = tickets_cfg
            config.save_project(raw, paths)
            say(f"✓ Updated tickets.server = {added}")
            updated_tickets = True
        elif added is None and old_server in removed:
            tickets_cfg["server"] = ""
            raw["tickets"] = tickets_cfg
            config.save_project(raw, paths)
            say("✓ Cleared tickets.server (no longer attached)")
            updated_tickets = True
    cfg = config.effective(global_cfg, raw)
    agents = root / "AGENTS.md"
    if updated_tickets or (
        agents.exists() and generator.BEGIN in agents.read_text(encoding="utf-8")
    ):
        generator.sync_project(root, cfg)


# ---- overview & status formatting ---------------------------------------------------------


def overview_lines(root: Path | None) -> list[str]:
    """Readable summary of ALL connected AI CLIs, GitHub accounts, and MCP connections."""
    global_cfg, project_raw, effective_cfg, has_project, providers = _project_context(root)
    managed_map, user_map = _project_servers(root, providers)
    saved_conns = connections.load(global_cfg)
    families = _all_families(global_cfg, root, providers)

    header = (
        f"Connected services — project: {root.name}"
        if has_project and root is not None
        else f"Connected services — {root.name} (not set up yet; showing global)"
        if root is not None
        else "Connected services (global)"
    )
    lines = [header, ""]

    # 1. AI agents
    lines.append("AI agents (harness claude | codex | agy):")
    for prov in PROVIDERS:
        profs = provider_profiles.for_provider(global_cfg, prov)
        eff_id = provider_profiles.selected_id(effective_cfg, prov)
        proj_id = (
            str((project_raw.get("providers") or {}).get(prov, "") or "") if has_project else ""
        )
        active = profs.get(eff_id)
        if active is not None:
            src = "this project" if proj_id else "global default"
            email = active.email or "signed in"
            extra = f" ({len(profs)} saved)" if len(profs) > 1 else ""
            lines.append(f"  ✓ {prov}: {active.id} ({email}) [{src}]{extra}")
        elif profs:
            lines.append(f"  • {prov}: CLI default ({len(profs)} saved)")
        else:
            lines.append(f"  • {prov}: CLI default (no saved profiles)")

    # 2. GitHub
    lines.append("")
    lines.append("GitHub (harness github):")
    git_accounts = accounts.load(global_cfg)
    git_active = accounts.chosen_id(root, effective_cfg) if root is not None else ""
    if git_accounts:
        parts = []
        for acc in git_accounts.values():
            mark = "*" if acc.id == git_active else ""
            parts.append(f"{mark}{acc.id} ({acc.login})")
        git_line = ", ".join(parts)
        if has_project and git_active in git_accounts:
            git_line += f"  [this project: {git_active}]"
        lines.append(f"  git: {git_line}")
    else:
        lines.append("  git: none saved")
    gh_mcps = families.get("github", [])
    if gh_mcps:
        ours_gh, yours_gh = _active_in_family("github", saved_conns, managed_map, user_map)
        active_gh = set(ours_gh) | set(yours_gh)
        parts = [f"*{n}" if n in active_gh else n for n in gh_mcps]
        state = f"  [active: {', '.join(sorted(active_gh))}]" if active_gh else "  [off here]"
        lines.append(f"  mcp: {', '.join(parts)}{state if has_project else ''}")

    # 3. Other connections & services
    lines.append("")
    lines.append("Connections (harness <name>):")
    other_fams = [f for f in families if f != "github"]
    if not other_fams:
        lines.append("  (none saved yet — run `harness connect` to add or import)")
    else:
        tickets_server = str((project_raw.get("tickets") or {}).get("server", "") or "")
        for fam in other_fams:
            names = families[fam]
            ours, yours = _active_in_family(fam, saved_conns, managed_map, user_map)
            active = sorted(set(ours) | set(yours))
            mark = "✓" if active else "•"
            if len(names) == 1 and names[0].lower() == fam:
                conn = saved_conns.get(names[0])
                detail = conn.about if (conn and conn.about) else ""
                status = (
                    f"active ({', '.join(managed_map.get(names[0], user_map.get(names[0], [])))})"
                    if active
                    else "off here"
                )
                suffix = f" — {detail}" if detail else ""
                proj_str = f" [{status}]" if has_project else ""
                lines.append(f"  {mark} {fam}{suffix}{proj_str}")
            else:
                listed = ", ".join(f"*{n}" if n in active else n for n in names)
                proj_str = ""
                if has_project:
                    if active:
                        t_note = f", tickets={tickets_server}" if tickets_server in active else ""
                        proj_str = f" [active: {', '.join(active)}{t_note}]"
                    else:
                        proj_str = " [off here]"
                lines.append(f"  {mark} {fam}: {listed}{proj_str}")

    lines.append("")
    lines.append(
        "Shortcuts: harness <name>  |  harness <name> <account|on|off>  |  harness connect"
    )
    return lines


def service_status_lines(family: str, root: Path | None) -> list[str]:
    """Detailed status lines for one service family (e.g. linear, sentry, zoho)."""
    global_cfg, project_raw, _, has_project, providers = _project_context(root)
    saved = connections.load(global_cfg)
    managed_map, user_map = _project_servers(root, providers)
    ours, yours = _active_in_family(family, saved, managed_map, user_map)
    active_all = set(ours) | set(yours)

    family_saved = [conn for conn in saved.values() if family_of(conn.name, conn.url) == family]
    cat_server = catalog.find(family)

    lines = [f"{family} connections ({len(family_saved)} saved):"]
    if not family_saved and cat_server is None:
        lines.append("  (none saved yet)")
    for conn in family_saved:
        is_on = conn.name in active_all
        missing = connections.missing_secrets(conn)
        mark = "✗" if missing else ("✓" if is_on else "•")
        desc = conn.about or conn.shown()
        tags = []
        if conn.name in managed_map:
            tags.append(f"active in {', '.join(managed_map[conn.name])}")
        elif conn.name in user_map:
            tags.append(f"yours in {', '.join(user_map[conn.name])}")
        if missing:
            tags.append(f"missing secrets: {', '.join(missing)}")
        tag_str = f" [{'; '.join(tags)}]" if tags else ""
        lines.append(f"  {mark} {conn.name}: {desc}{tag_str}")

    if cat_server is not None and cat_server.name not in saved:
        is_on = cat_server.name in active_all
        mark = "✓" if is_on else "•"
        tags = []
        if cat_server.name in managed_map:
            tags.append(f"active in {', '.join(managed_map[cat_server.name])}")
        elif cat_server.name in user_map:
            tags.append(f"yours in {', '.join(user_map[cat_server.name])}")
        tags.append("built-in catalog")
        lines.append(f"  {mark} {cat_server.name}: {cat_server.about} [{'; '.join(tags)}]")

    if has_project and root is not None:
        tickets_server = str((project_raw.get("tickets") or {}).get("server", "") or "")
        if active_all:
            active_str = ", ".join(sorted(active_all))
            t_note = f" (tickets.server = {tickets_server})" if tickets_server in active_all else ""
            lines.append(f"Project ({root.name}): {active_str}{t_note}")
        else:
            lines.append(f"Project ({root.name}): off (not added to this project)")
    elif root is not None:
        lines.append(f"Project ({root.name}): not set up yet (managing global connections)")
    else:
        lines.append("Not inside a project (managing global connections).")
    return lines


def github_status_lines(root: Path | None) -> list[str]:
    """Detailed status lines for `harness github` (both Git accounts and GitHub MCPs)."""
    global_cfg, _, effective_cfg, has_project, providers = _project_context(root)
    git_accounts = accounts.load(global_cfg)
    current_git = accounts.chosen_id(root, effective_cfg) if root is not None else ""
    saved_conns = connections.load(global_cfg)
    managed_map, user_map = _project_servers(root, providers)
    ours_mcp, yours_mcp = _active_in_family("github", saved_conns, managed_map, user_map)
    active_mcp = set(ours_mcp) | set(yours_mcp)
    gh_mcps = [c for c in saved_conns.values() if family_of(c.name, c.url) == "github"]

    lines = [f"GitHub git accounts ({len(git_accounts)} saved):"]
    if not git_accounts:
        lines.append("  (none saved yet)")
    for acc in git_accounts.values():
        mark = "✓" if acc.id == current_git else "•"
        key = f", key {acc.ssh_key}" if acc.ssh_key else ""
        tag = " [this project]" if has_project and acc.id == current_git else ""
        lines.append(f"  {mark} {acc.id}: {acc.login} <{acc.email}>{key}{tag}")

    lines.append(f"GitHub MCP connections ({len(gh_mcps)} saved):")
    if not gh_mcps:
        lines.append("  (none saved yet)")
    for conn in gh_mcps:
        is_on = conn.name in active_mcp
        mark = "✓" if is_on else "•"
        tags = []
        if conn.name in managed_map:
            tags.append(f"active in {', '.join(managed_map[conn.name])}")
        elif conn.name in user_map:
            tags.append(f"yours in {', '.join(user_map[conn.name])}")
        tag_str = f" [{'; '.join(tags)}]" if tags else ""
        lines.append(f"  {mark} {conn.name}: {conn.about or conn.shown()}{tag_str}")

    if root is not None:
        git_desc = (
            f"{current_git} ({git_accounts[current_git].login})"
            if current_git in git_accounts
            else "system default"
        )
        mcp_desc = ", ".join(sorted(active_mcp)) if active_mcp else "off"
        lines.append(f"Project ({root.name}): git = {git_desc} | mcp = {mcp_desc}")
    else:
        lines.append("Not inside a project (managing global GitHub settings).")
    return lines


# ---- direct switch actions ----------------------------------------------------------------


def apply_service_switch(
    family: str,
    target: str,
    *,
    root: Path | None,
    say: Callable[[str], None] = print,
) -> bool:
    """Enable, disable, or switch a service connection in the current project."""
    if root is None:
        say("Run this inside your app's git repository to change project connections.")
        return False
    global_cfg, _, _, has_project, providers = _project_context(root)
    if not has_project:
        say("Run `mobile-harness setup project` in this project first.")
        return False
    ok_run, _ = _ensure_not_running(root, say)
    if not ok_run:
        return False

    saved = connections.load(global_cfg)
    managed_map, user_map = _project_servers(root, providers)
    ours, yours = _active_in_family(family, saved, managed_map, user_map)

    family_saved = [c.name for c in saved.values() if family_of(c.name, c.url) == family]
    cat_server = catalog.find(family)
    candidates = list(family_saved)
    if cat_server is not None and cat_server.name not in candidates:
        candidates.append(cat_server.name)

    low = target.strip().lower()
    if low in ("off", "none", "remove"):
        if not ours:
            if yours:
                say(
                    f"{family} is defined manually in your CLI files ({', '.join(yours)}); "
                    "mobile-harness leaves your own entries alone."
                )
                return False
            say(f"{family} is already off in {root.name}.")
            return True
        try:
            changes = plan(root, [], ours, providers)
        except McpError as exc:
            say(f"Could not update MCP files: {exc}")
            return False
        apply(root, changes)
        _sync_tickets_and_rules(root, family, ours, None, say)
        say(f"✓ Turned off {family} in {root.name} (removed: {', '.join(ours)}).")
        return True

    if low == "on":
        if len(family_saved) == 1:
            chosen_name = family_saved[0]
        elif not family_saved and cat_server is not None:
            chosen_name = cat_server.name
        elif len(family_saved) > 1:
            say(
                f"{family} has multiple accounts ({', '.join(family_saved)}). "
                f"Pick one: harness {family} <name>"
            )
            return False
        else:
            say(f"No saved {family} connection yet. Run: harness {family}")
            return False
    else:
        chosen_name, matches = _match_variant(family, target, candidates)
        if chosen_name is None:
            if matches:
                say(f"Ambiguous '{target}' for {family}: matches {', '.join(matches)}.")
            elif candidates:
                say(
                    f"No {family} connection matching '{target}'. "
                    f"Available: {', '.join(candidates)} (or 'off')."
                )
            else:
                say(f"No saved {family} connections yet. Run: harness {family}")
            return False

    server = lookup(chosen_name, global_cfg)
    if server is None:
        say(f"Could not load definition for {chosen_name}.")
        return False
    conn = saved.get(chosen_name)
    if conn is not None:
        missing = connections.missing_secrets(conn)
        if missing:
            say(
                f"Cannot enable {chosen_name}: missing secrets ({', '.join(missing)}). "
                f"Run: mobile-harness connections secret {missing[0]}"
            )
            return False

    to_remove = [name for name in ours if name != chosen_name]
    try:
        changes = plan(root, [server], to_remove, providers)
    except McpError as exc:
        say(f"Could not update MCP files: {exc}")
        return False

    if not changes and chosen_name in managed_map:
        _sync_tickets_and_rules(root, family, to_remove, chosen_name, say)
        say(f"✓ {root.name} already uses {chosen_name}.")
        return True

    apply(root, changes)
    _sync_tickets_and_rules(root, family, to_remove, chosen_name, say)
    clis = [c.cli for c in changes if chosen_name in c.added] or managed_map.get(chosen_name, [])
    swapped = f" (replaced {', '.join(to_remove)})" if to_remove else ""
    say(f"✓ {root.name} now uses {chosen_name} ({', '.join(clis)}){swapped}.")
    for change in changes:
        for skipped in change.skipped:
            say(f"  note: {change.rel} left {skipped} alone (defined by you)")
    if _is_oauth_remote(
        conn, cat_server if chosen_name == (cat_server.name if cat_server else "") else None
    ):
        say("  " + _oauth_hint(chosen_name))
    return True


def _matching_github_mcp(
    account: accounts.Account, saved: dict[str, connections.Connection]
) -> str | None:
    """Find a uniquely matching GitHub MCP connection for a GitHub Account."""
    gh_conns = [c.name for c in saved.values() if family_of(c.name, c.url) == "github"]
    if not gh_conns:
        return None
    login_low = account.login.lower()
    id_low = account.id.lower()
    by_login = [n for n in gh_conns if login_low and login_low in n.lower()]
    if len(by_login) == 1:
        return by_login[0]
    by_id = [n for n in gh_conns if id_low in n.lower()]
    if len(by_id) == 1:
        return by_id[0]
    return None


def apply_github_switch(
    target: str,
    *,
    root: Path | None,
    include_mcp: bool = True,
    say: Callable[[str], None] = print,
) -> bool:
    """Switch a project's GitHub Git account (and matching GitHub MCP) or GitHub MCP only."""
    if root is None:
        say("Run this inside your app's git repository.")
        return False
    global_cfg, _, _, has_project, _ = _project_context(root)
    git_accounts = accounts.load(global_cfg)
    saved_conns = connections.load(global_cfg)
    gh_mcps = [c.name for c in saved_conns.values() if family_of(c.name, c.url) == "github"]
    low = target.strip().lower()

    if low == "off":
        return apply_service_switch("github", "off", root=root, say=say)

    # Check if user explicitly named an MCP server (e.g. github-hamoda96 or hamoda96)
    matched_mcp, _ = _match_variant("github", target, gh_mcps)
    if low != "none" and low not in git_accounts and matched_mcp is not None:
        return apply_service_switch("github", matched_mcp, root=root, say=say)

    chosen_account: accounts.Account | None = None
    if low != "none":
        # Match by id or GitHub login
        chosen_account = git_accounts.get(target) or next(
            (a for a in git_accounts.values() if a.login.lower() == low), None
        )
        if chosen_account is None:
            names = [*git_accounts, *gh_mcps]
            say(
                f"No GitHub account or MCP matching '{target}'. "
                f"Available: {', '.join(names) or 'none'} (or 'none' / 'off')."
            )
            return False

    paths = ProjectPaths(root)
    task_open = paths.config.exists() and TaskStore(paths).active() is not None
    git_ok = True
    if task_open:
        say(
            "Note: a task is open, so git commit identity was left unchanged "
            "(finish or close the task first to switch git author)."
        )
        git_ok = False
    else:
        chosen_plan = accounts.plan(root, chosen_account)
        for note in chosen_plan.notes:
            say(f"Note: {note}")
        accounts.apply(root, chosen_plan)
        if paths.config.exists():
            raw = toml_io.load(paths.config)
            raw.setdefault("git", {})["account"] = chosen_account.id if chosen_account else ""
            config.save_project(raw, paths)
        if chosen_account is None:
            say("✓ This project uses the computer's own git name and email.")
        else:
            say(f"✓ This project commits as {chosen_account.name} <{chosen_account.email}>.")

    mcp_ok = True
    if include_mcp and has_project and chosen_account is not None:
        paired = _matching_github_mcp(chosen_account, saved_conns)
        if paired is not None:
            mcp_ok = apply_service_switch("github", paired, root=root, say=say)
    return git_ok or mcp_ok


# ---- interactive flows --------------------------------------------------------------------


def _probe_or_login(
    name: str,
    conn: connections.Connection | None,
    srv: catalog.Server | None,
    p: Prompter,
    runner: Callable[..., Any],
) -> None:
    if _is_oauth_remote(conn, srv):
        p.say(_oauth_hint(name))
        codex_exe = shutil.which("codex")
        if codex_exe and p.confirm(f"Run `codex mcp login {name}` now?", True):
            try:
                runner([codex_exe, "mcp", "login", name], check=False)
            except OSError as exc:
                p.say(f"Could not run codex: {exc}")
        return
    if conn is None:
        p.say(f"{name} is a built-in catalog server (no credentials to probe here).")
        return
    missing = connections.missing_secrets(conn)
    if missing:
        p.say(f"✗ {name}: missing secrets ({', '.join(missing)})")
        p.say(f"  fix: mobile-harness connections secret {missing[0]}")
        return
    if conn.needs_launcher:
        argv = [sys.executable, "-m", "mobile_harness", "mcp", "run", conn.name]
        env = None
    else:
        argv, env = [conn.command, *conn.args], {**os.environ, **dict(conn.env)}
    p.say(f"Testing {name}...")
    result = client.probe(argv, env=env)
    if not result.ok:
        p.say(f"✗ {name}: {result.problem}")
    else:
        p.say(f"✓ {name}: {result.server or 'server'} responded with {len(result.tools)} tools.")


def _add_connection_flow(
    family: str | None,
    p: Prompter,
    root: Path | None,
) -> None:
    global_cfg = config.load_global()
    have = connections.load(global_cfg)
    default_url = DEFAULT_URLS.get(family or "", "")

    if family and default_url:
        label = p.text(
            f"Short label for this {family} account (e.g. personal, shipblu, work)", "work"
        )
        name = label if label.startswith((f"{family}-", f"{family}_")) else f"{family}-{label}"
        url = p.text("MCP server URL", default_url).strip()
        about = p.text("Short description / email label (optional, Enter to skip)", "").strip()
        conn = connections.Connection(name, "http", url=url, about=about)
    else:
        suggested = f"{family}-work" if family else ""
        name = p.text("Connection name (letters, digits, - or _)", suggested).strip()
        while not connections.NAME.match(name) or name in have or catalog.find(name) is not None:
            if name in have or catalog.find(name) is not None:
                p.say(f"{name} already exists.")
            else:
                p.say("Use letters, digits, - or _ (up to 64 characters).")
            name = p.text("Connection name", "").strip()
        kind = p.choose("Connection type:", ["Remote URL (HTTP / OAuth)", "Local command (stdio)"])
        if kind.startswith("Remote"):
            url = p.text("Server URL (leave empty to type hidden)", default_url).strip()
            forced: set[str] = set()
            if not url:
                url = p.secret("Server URL (hidden)")
                forced.add("url")
            headers: list[tuple[str, str]] = []
            while p.confirm("Add an HTTP header (e.g. Authorization)?", False):
                h_key = p.text("Header name", "Authorization").strip()
                if h_key:
                    h_val = p.secret(f"{h_key} value (hidden)")
                    headers.append((h_key, h_val))
                    forced.add(f"header/{h_key}")
            about = p.text("Short description / account label (optional)", "").strip()
            conn = connections.Connection(
                name, "http", url=url, headers=tuple(headers), about=about
            )
            raw_secrets = {
                **connections.secret_fields(conn),
                **{f: dict(conn.fields())[f] for f in forced if dict(conn.fields()).get(f)},
            }
        else:
            cmd_line = p.text("Command to run (e.g. npx -y @org/mcp-server)", "").strip()
            if not cmd_line:
                p.say("Nothing saved: empty command.")
                return
            parts = shlex.split(cmd_line)
            env_pairs: list[tuple[str, str]] = []
            forced = set()
            while p.confirm("Add a secret environment variable (stored in keychain)?", False):
                e_key = p.text("Env variable name", "").strip()
                if e_key:
                    e_val = p.secret(f"{e_key} (hidden)")
                    env_pairs.append((e_key, e_val))
                    forced.add(f"env/{e_key}")
            about = p.text("Short description / account label (optional)", "").strip()
            conn = connections.Connection(
                name,
                "stdio",
                command=parts[0],
                args=tuple(parts[1:]),
                env=tuple(env_pairs),
                about=about,
            )
            raw_secrets = {
                **connections.secret_fields(conn),
                **{f: dict(conn.fields())[f] for f in forced if dict(conn.fields()).get(f)},
            }
        if raw_secrets:
            if not credstore.backend():
                p.say("Cannot save secrets: no credential store available on this machine.")
                return
            try:
                conn = connections.save_secrets(connections.Found(conn, ["you"], raw_secrets))
            except credstore.StoreError as exc:
                p.say(f"Not saved: {exc}")
                return

    if name in have or catalog.find(name) is not None:
        p.say(f"Not saved: {name} already exists.")
        return
    problems = connections.problems({"connections": {name: conn.to_cfg()}})
    if problems:
        p.say("Not saved: " + "; ".join(problems))
        return
    updated = deep_merge(global_cfg, {})
    updated.setdefault("connections", {})[name] = conn.to_cfg()
    config.save_global(updated)
    p.say(f"✓ Saved {name}: {conn.about or conn.shown()}")

    fam = family_of(name, conn.url)
    if (
        root is not None
        and ProjectPaths(root).config.exists()
        and p.confirm(f"Use {name} in this project ({root.name}) now?", True)
    ):
        apply_service_switch(fam, name, root=root, say=p.say)


def _remove_connection_flow(family: str, p: Prompter, root: Path | None) -> None:
    global_cfg, _, _, has_project, providers = _project_context(root)
    saved = connections.load(global_cfg)
    items = [c for c in saved.values() if family_of(c.name, c.url) == family]
    if not items:
        return
    labels = {f"{c.name} ({c.about or c.shown()})": c.name for c in items}
    pick = p.choose(f"Which {family} connection do you want to remove?", list(labels))
    name = labels[pick]
    conn = saved[name]
    if not p.confirm(f"Remove {name} from your global connections?", False):
        return
    if has_project and root is not None:
        managed_map, _ = _project_servers(root, providers)
        if name in managed_map:
            apply_service_switch(family, "off", root=root, say=p.say)
    updated = deep_merge(global_cfg, {})
    updated.setdefault("connections", {}).pop(name, None)
    gone = connections.forget_secrets(conn)
    config.save_global(updated)
    extra = f" and {len(gone)} secret(s)" if gone else ""
    p.say(f"✓ Removed {name}{extra}.")


def _add_github_account_flow(p: Prompter, root: Path | None) -> None:
    global_cfg = config.load_global()
    existing = accounts.load(global_cfg)
    aid = p.text("Short name for this GitHub account (e.g. personal, work, madar)", "work").strip()
    while not accounts.ID.match(aid):
        aid = p.text("Use lowercase letters, digits, - or _", "work").strip()
    login = p.text("GitHub username", "").strip()
    name = p.text("Git commit author name", login).strip()
    email = p.text("Git commit email", "").strip()
    keys = accounts.ssh_keys()
    ssh_key = ""
    if keys:
        none_opt = "None (use HTTPS / gh or default SSH key)"
        pick = p.choose("SSH private key:", [*keys, none_opt], none_opt)
        ssh_key = "" if pick == none_opt else pick
    else:
        ssh_key = p.text("Path to SSH private key (optional, Enter to skip)", "").strip()
    acc = accounts.Account(aid, login, name, email, "github.com", ssh_key)
    updated = deep_merge(global_cfg, {})
    updated.setdefault("accounts", {})[acc.id] = acc.to_cfg()
    problems = [m for m in accounts.problems(updated) if m.startswith(f"accounts.{acc.id}")]
    if problems:
        p.say("Not saved: " + "; ".join(problems))
        return
    config.save_global(updated)
    p.say(f"✓ {'Updated' if aid in existing else 'Saved'} GitHub account {acc.label()}")
    if root is not None and p.confirm(f"Use {aid} in this project ({root.name}) now?", True):
        apply_github_switch(aid, root=root, include_mcp=True, say=p.say)


def manage_service(
    family: str,
    p: Prompter,
    root: Path | None,
    *,
    runner: Callable[..., Any] = subprocess.run,
    back_label: str = "Done",
) -> int:
    """Interactive menu for a single service family (`harness linear`, `harness sentry`, etc.)."""
    while True:
        for line in service_status_lines(family, root):
            p.say(line)
        p.say("")
        global_cfg, _, _, has_project, providers = _project_context(root)
        saved = connections.load(global_cfg)
        managed_map, user_map = _project_servers(root, providers)
        ours, yours = _active_in_family(family, saved, managed_map, user_map)
        active = set(ours) | set(yours)

        family_saved = [c for c in saved.values() if family_of(c.name, c.url) == family]
        cat_server = catalog.find(family)
        candidates = [c.name for c in family_saved]
        if cat_server is not None and cat_server.name not in candidates:
            candidates.append(cat_server.name)

        switch_opt = f"Switch / enable {family} for this project"
        enable_opt = f"Enable {candidates[0]} in this project" if len(candidates) == 1 else ""
        off_opt = f"Turn off {family} in this project"
        add_opt = f"Add a new {family} connection"
        test_opt = f"Sign in / test {family} connection"
        remove_opt = f"Remove a saved {family} connection"

        options: list[str] = []
        if has_project:
            if len(candidates) > 1:
                options.append(switch_opt)
            elif len(candidates) == 1 and candidates[0] not in active:
                options.append(enable_opt)
            if ours:
                options.append(off_opt)
        options.append(add_opt)
        if candidates:
            options.append(test_opt)
        if family_saved:
            options.append(remove_opt)
        options.append(back_label)

        choice = p.choose(f"Manage {family}:", options, back_label)
        if choice == back_label:
            return 0
        if choice == switch_opt and root is not None:
            labels: dict[str, str] = {}
            for c in family_saved:
                labels[f"{c.name} ({c.about or c.shown()})"] = c.name
            if cat_server is not None and cat_server.name not in saved:
                labels[f"{cat_server.name} (built-in catalog)"] = cat_server.name
            turn_off = "Off (remove from this project)"
            pick = p.choose(
                f"Which {family} connection should {root.name} use?", [*labels, turn_off]
            )
            target = "off" if pick == turn_off else labels[pick]
            apply_service_switch(family, target, root=root, say=p.say)
        elif choice == enable_opt and root is not None:
            apply_service_switch(family, candidates[0], root=root, say=p.say)
        elif choice == off_opt and root is not None:
            apply_service_switch(family, "off", root=root, say=p.say)
        elif choice == add_opt:
            _add_connection_flow(family, p, root)
        elif choice == test_opt:
            if len(candidates) == 1:
                chosen = candidates[0]
            else:
                chosen = p.choose(f"Which {family} connection?", candidates)
            _probe_or_login(
                chosen,
                saved.get(chosen),
                cat_server if cat_server and chosen == cat_server.name else None,
                p,
                runner,
            )
        elif choice == remove_opt:
            _remove_connection_flow(family, p, root)
        p.say("")


def manage_github(
    p: Prompter,
    root: Path | None,
    *,
    runner: Callable[..., Any] = subprocess.run,
    back_label: str = "Done",
) -> int:
    """Interactive menu for `harness github` (Git accounts + GitHub MCP connections)."""
    while True:
        for line in github_status_lines(root):
            p.say(line)
        p.say("")
        global_cfg, _, _, has_project, providers = _project_context(root)
        git_accounts = accounts.load(global_cfg)
        saved_conns = connections.load(global_cfg)
        gh_mcps = [c for c in saved_conns.values() if family_of(c.name, c.url) == "github"]
        managed_map, _ = _project_servers(root, providers)
        ours_mcp, _ = _active_in_family("github", saved_conns, managed_map, {})

        switch_both = "Switch this project's GitHub account (git + matching MCP)"
        switch_mcp = "Switch / toggle GitHub MCP only"
        add_git = "Add a new GitHub git account"
        add_mcp = "Add a new GitHub MCP connection"
        test_mcp = "Test a GitHub MCP connection"
        remove_opt = "Remove a GitHub account or MCP connection"

        options: list[str] = []
        if root is not None and git_accounts:
            options.append(switch_both)
        if has_project and (gh_mcps or ours_mcp):
            options.append(switch_mcp)
        options.append(add_git)
        options.append(add_mcp)
        if gh_mcps:
            options.append(test_mcp)
        if git_accounts or gh_mcps:
            options.append(remove_opt)
        options.append(back_label)

        choice = p.choose("Manage GitHub:", options, back_label)
        if choice == back_label:
            return 0
        if choice == switch_both and root is not None:
            labels = {acc.label(): acc.id for acc in git_accounts.values()}
            sys_default = "None (computer's own git name and email)"
            pick = p.choose(f"Which GitHub account should {root.name} use?", [*labels, sys_default])
            target = "none" if pick == sys_default else labels[pick]
            apply_github_switch(target, root=root, include_mcp=True, say=p.say)
        elif choice == switch_mcp and root is not None:
            labels = {f"{c.name} ({c.about or c.shown()})": c.name for c in gh_mcps}
            turn_off = "Off (remove GitHub MCP from this project)"
            pick = p.choose(f"Which GitHub MCP should {root.name} use?", [*labels, turn_off])
            target = "off" if pick == turn_off else labels[pick]
            apply_service_switch("github", target, root=root, say=p.say)
        elif choice == add_git:
            _add_github_account_flow(p, root)
        elif choice == add_mcp:
            _add_connection_flow("github", p, root)
        elif choice == test_mcp:
            chosen = (
                gh_mcps[0].name
                if len(gh_mcps) == 1
                else p.choose("Which GitHub MCP?", [c.name for c in gh_mcps])
            )
            _probe_or_login(chosen, saved_conns.get(chosen), None, p, runner)
        elif choice == remove_opt:
            items: dict[str, tuple[str, str]] = {}
            for acc in git_accounts.values():
                items[f"[git] {acc.label()}"] = ("git", acc.id)
            for c in gh_mcps:
                items[f"[mcp] {c.name}"] = ("mcp", c.name)
            pick = p.choose("Which one do you want to remove?", list(items))
            kind, ident = items[pick]
            if kind == "git":
                if p.confirm(f"Remove GitHub account {ident}?", False):
                    updated = deep_merge(global_cfg, {})
                    updated.setdefault("accounts", {}).pop(ident, None)
                    if updated.get("git", {}).get("account") == ident:
                        updated["git"]["account"] = ""
                    config.save_global(updated)
                    p.say(f"✓ Removed GitHub account {ident}.")
            else:
                if p.confirm(f"Remove GitHub MCP {ident}?", False):
                    if has_project and root is not None and ident in managed_map:
                        apply_service_switch("github", "off", root=root, say=p.say)
                    updated = deep_merge(global_cfg, {})
                    updated.setdefault("connections", {}).pop(ident, None)
                    connections.forget_secrets(saved_conns[ident])
                    config.save_global(updated)
                    p.say(f"✓ Removed GitHub MCP {ident}.")
        p.say("")


def manage_connect(
    p: Prompter,
    root: Path | None,
    *,
    runner: Callable[..., Any] = subprocess.run,
) -> int:
    """Top-level interactive dashboard for `harness connect`."""
    add_new = "Add a new connection"
    done = "Done"
    while True:
        for line in overview_lines(root):
            p.say(line)
        p.say("")
        global_cfg, _, _, _, providers = _project_context(root)
        families = _all_families(global_cfg, root, providers)

        entries: dict[str, tuple[str, str]] = {}
        for prov in PROVIDERS:
            entries[f"AI agent: {prov}"] = ("provider", prov)
        entries["GitHub (git + MCP)"] = ("github", "github")
        for fam in families:
            if fam != "github":
                entries[f"Connection: {fam}"] = ("service", fam)

        options = [*entries, add_new, done]
        choice = p.choose("Choose what to manage:", options, done)
        if choice == done:
            return 0
        if choice == add_new:
            _add_connection_flow(None, p, root)
            p.say("")
            continue
        kind, name = entries[choice]
        p.say("")
        if kind == "provider":
            provider_manage.manage_provider(name, p, root, runner=runner, back_label="Back")
        elif kind == "github":
            manage_github(p, root, runner=runner, back_label="Back")
        else:
            manage_service(name, p, root, runner=runner, back_label="Back")
        p.say("")
