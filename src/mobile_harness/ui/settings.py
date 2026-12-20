"""Project setup and the same account switches used by harness connect."""

from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlsplit

from .. import accounts, architecture, config, doctor
from ..config.schema import EFFICIENCY_MODES, PROVIDERS, ROLES
from ..core import snapshot
from ..core.tasks import TaskStore
from ..mcp import catalog, client, connect, connections
from ..paths import ProjectPaths
from ..platforms.android import project as android
from ..platforms.detect import detect
from ..providers import REGISTRY, manage, profiles
from ..providers.fallback import Health
from ..rules import generator
from ..scan import scan


def options(root: Path):
    cfg = config.load_global()
    platforms = detect(root).platforms
    return dict(
        platforms=platforms,
        providers=cfg["privacy"]["allowed_providers"],
        accounts=list(accounts.load(cfg)),
        connections=list(connections.load(cfg)),
        architecture={
            p: [a.id for a in architecture.for_platform(p)]
            for p in platforms
            if p in architecture.PLATFORMS
        },
    )


def setup(root: Path, data: dict):
    paths = ProjectPaths(root)
    if paths.config.exists():
        raise ValueError("This project is already configured.")
    opts = options(root)
    allowed = data["providers"]
    backend = data["backend"]
    if not allowed or not set(allowed) <= set(opts["providers"]) or data["lead"] not in allowed:
        raise ValueError("Choose allowed providers and a Lead.")
    if backend not in ("local", "development", "staging", "test", "qa"):
        raise ValueError("Select a non-production backend.")
    cfg = config.load_project(paths)
    cfg["privacy"] = {"allowed_providers": allowed}
    cfg["lead"] = {"provider": data["lead"]}
    cfg["project"].update(platforms=opts["platforms"], backend_env=backend)
    if "android" in opts["platforms"]:
        cfg["locales"]["supported"] = sorted({"en", *android.translation_locales(root)})
    cfg["architecture"] = data.get("architecture", {})
    global_cfg = config.load_global()
    issues = config.validate(config.effective(global_cfg, cfg))
    if issues:
        raise ValueError("\n".join(issues))
    paths.ensure()
    snapshot.ensure_excluded(root)
    config.save_project(cfg, paths)
    scan(root, cfg)
    generator.sync_project(root, config.effective(global_cfg, cfg))
    notes = []
    if account := data.get("account"):
        connect.apply_github_switch(account, root=root, say=notes.append)
    saved = connections.load(global_cfg)
    for name in data.get("connections", []):
        family = connect.family_of(name, saved[name].url)
        connect.apply_service_switch(family, name, root=root, say=notes.append)
    return {"message": "\n".join(notes) or "Project ready."}


def hub(root: Path):
    global_cfg, _, cfg, _, allowed = connect._project_context(root)
    agents = []
    for name in PROVIDERS:
        selected = profiles.selected_id(cfg, name)
        choices = [profiles.Profile(name, ""), *profiles.for_provider(global_cfg, name).values()]
        for p in choices:
            agents.append(
                dict(
                    provider=name,
                    id=p.id,
                    active=selected == p.id,
                    email=p.email,
                    login=profiles.login_hint(name, p.dir),
                    cooldown=Health().reason(name, profile=p.id),
                )
            )
    saved = connections.load(global_cfg)
    managed, manual = connect._project_servers(root, allowed)
    names = sorted(
        ({s.name for s in catalog.SERVERS} | set(saved) | set(managed) | set(manual))
        - {"mobile-harness"}
    )
    services = []
    for name in names:
        c = saved.get(name)
        family = connect.family_of(name, c.url if c else "")
        detail = c.shown() if c and not connections.secret_fields(c) else ""
        services.append(
            dict(
                name=name,
                family=family,
                active=name in managed or name in manual,
                manual=name in manual,
                detail=detail,
            )
        )
    return dict(
        agents=agents,
        lead=cfg["lead"]["provider"],
        allowed=allowed,
        efficiency=cfg.get("efficiency", {}).get("mode", "balanced"),
        accounts=[
            dict(id=a.id, email=a.email, login=a.login) for a in accounts.load(global_cfg).values()
        ],
        github=accounts.chosen_id(root, cfg),
        services=services,
    )


def status():
    cfg = config.load_global()
    result = []
    for name in PROVIDERS:
        for p in [profiles.Profile(name, ""), *profiles.for_provider(cfg, name).values()]:
            auth = profiles.auth_status(name, p.dir)
            result.append(dict(provider=name, id=p.id, email=auth.email, ok=auth.logged_in))
    return result


def add(data):
    cfg = config.load_global()
    kind, name = data["kind"], data["name"]
    if not profiles.ID.fullmatch(name) or name in ("none", "default", "on", "off"):
        raise ValueError("Use a short lowercase name, digits, underscores or hyphens.")
    if kind in PROVIDERS:
        section = cfg["provider_profiles"][kind]
        folder = data.get("dir", "")
        if folder and (kind == "agy" or not Path(folder).expanduser().is_absolute()):
            raise ValueError("Use an absolute profile directory for Claude or Codex.")
        value = profiles.Profile(kind, name, folder, data.get("email", "")).to_cfg()
    elif kind == "github":
        section = cfg["accounts"]
        value = accounts.Account(name, data["login"], data["author"], data["email"]).to_cfg()
    elif kind == "mcp":
        section = cfg["connections"]
        url = data["url"]
        conn = connections.Connection(name, "http", url=url)
        parts = urlsplit(url)
        if (
            catalog.find(name)
            or parts.scheme != "https"
            or not parts.hostname
            or parts.username
            or parts.query
            or parts.fragment
            or connections.secret_fields(conn)
        ):
            raise ValueError(
                "Use a new name and public HTTPS URL. Use harness connect for secrets."
            )
        value = conn.to_cfg()
    else:
        raise ValueError("Unknown account type.")
    if name in section:
        raise ValueError("That name is already in use.")
    section[name] = value
    issues = profiles.problems(cfg) + accounts.problems(cfg) + connections.problems(cfg)
    if issues:
        raise ValueError("\n".join(issues))
    config.save_global(cfg)
    return {"message": f"Saved {name}."}


def switch(root: Path, data: dict):
    kind, target = data["kind"], data["target"]
    notes = []
    if kind in PROVIDERS:
        ok = manage.apply_use(kind, target, root=root, scope="project", say=notes.append)
    elif kind == "github":
        ok = connect.apply_github_switch(target, root=root, say=notes.append)
    elif kind == "lead":
        paths = ProjectPaths(root)
        cfg = config.load_project(paths)
        merged = config.effective(config.load_global(), cfg)
        if target not in merged["privacy"]["allowed_providers"]:
            raise ValueError("Provider disabled by project privacy settings.")
        cfg.setdefault("lead", {})["provider"] = target
        config.save_project(cfg, paths)
        return {"message": f"Lead switched to {target}."}
    elif kind == "role":
        role = str(data.get("role", ""))
        if role not in ("lead", *ROLES):
            raise ValueError("This role uses local checks and cannot switch providers.")
        paths = ProjectPaths(root)
        cfg = config.load_project(paths)
        merged = config.effective(config.load_global(), cfg)
        if target not in merged["privacy"]["allowed_providers"]:
            raise ValueError("Provider disabled by project privacy settings.")
        if role == "lead":
            cfg.setdefault("lead", {})["provider"] = target
        else:
            existing = list(merged["roles"][role]["providers"])
            ordered = [target, *[p for p in existing if p != target]]
            cfg.setdefault("roles", {}).setdefault(role, {})["providers"] = ordered
            store = TaskStore(paths)
            if (active_task := store.active()) is not None and role in active_task.models:
                active_task.models.pop(role, None)
                store.save(active_task)
        config.save_project(cfg, paths)
        if "profile" in data and data["profile"] is not None:
            ok = manage.apply_use(
                target, str(data["profile"]) or "none", root=root, scope="project", say=notes.append
            )
            if not ok:
                raise ValueError("\n".join(notes))
        merged_after = config.effective(config.load_global(), config.load_project(paths))
        Health().clear(target, profile=profiles.selected_id(merged_after, target))
        label = "QA" if role == "qa" else role.capitalize()
        return {"message": "\n".join(notes) or f"{label} switched to {target}."}
    elif kind == "efficiency":
        if target not in EFFICIENCY_MODES:
            raise ValueError(f"Choose one of: {', '.join(EFFICIENCY_MODES)}.")
        paths = ProjectPaths(root)
        cfg = config.load_project(paths)
        cfg.setdefault("efficiency", {})["mode"] = target
        config.save_project(cfg, paths)
        descriptions = {
            "auto": (
                "Auto mode: inspects task scope & risk (0 tokens) "
                "and picks Fast, Balanced, or Thorough."
            ),
            "fast": (
                "Fast mode: zero-token checks instead of QA on S & M while no risk is found "
                "(lowest tokens). A risk always gets QA."
            ),
            "balanced": "Balanced mode: Zero-MCP sub-agents, delta resume & compact diffs.",
            "thorough": "Thorough mode: full diffs, full effort & cross-vendor QA.",
        }
        return {"message": descriptions[target]}
    elif kind == "mcp":
        ok = connect.apply_service_switch(data["family"], target, root=root, say=notes.append)
    else:
        raise ValueError("Unknown service.")
    if not ok:
        raise ValueError("\n".join(notes))
    return {"message": "\n".join(notes)}


def probe(name):
    import sys

    c = connections.load(config.load_global()).get(name)
    if connect._is_oauth_remote(c, catalog.find(name)):
        return {"message": connect._oauth_hint(name)}
    if c is None:
        return {"message": "Check this server from its CLI with the MCP tools list."}
    if connections.missing_secrets(c):
        raise ValueError("Missing credentials. Run harness connect in your terminal.")
    result = client.probe([sys.executable, "-m", "mobile_harness", "mcp", "run", name])
    if not result.ok:
        raise ValueError("Probe failed. Run harness connections check in your terminal.")
    return {"message": f"{name} responded with {len(result.tools)} tools."}


def browse(raw: str = "") -> dict:
    """List local directories so browser users can pick a Git project without typing a path."""
    home = Path.home().resolve()
    target = Path(raw).expanduser().resolve() if raw.strip() else home
    if not target.exists() or not target.is_dir():
        raise ValueError("Folder not found.")
    quick = []
    seen: set[Path] = set()
    candidates = [
        ("Home", home),
        ("Projects", home / "projects"),
        ("Projects", home / "Projects"),
        ("Android Studio", home / "AndroidStudioProjects"),
        ("Developer", home / "Developer"),
        ("Documents", home / "Documents"),
        ("Desktop", home / "Desktop"),
    ]
    for label, folder in candidates:
        try:
            resolved = folder.resolve()
            if resolved.is_dir() and resolved not in seen:
                seen.add(resolved)
                quick.append(dict(label=label, path=str(resolved)))
        except OSError:
            continue
    entries = []
    try:
        for child in target.iterdir():
            if child.name.startswith("."):
                continue
            try:
                if not child.is_dir():
                    continue
                is_git = (child / ".git").exists()
                configured = (child / ".mobile-harness" / "project.toml").is_file()
                entries.append(
                    dict(
                        name=child.name,
                        path=str(child.resolve()),
                        isGit=is_git,
                        configured=configured,
                    )
                )
            except OSError:
                continue
    except OSError as exc:
        raise ValueError("Cannot open this folder.") from exc
    entries.sort(key=lambda e: (not e["isGit"], e["name"].lower()))
    parent = str(target.parent) if target.parent != target else ""
    return dict(
        path=str(target),
        parent=parent,
        isGit=(target / ".git").exists(),
        quick=quick,
        entries=entries[:200],
    )


def health(root: Path):
    return dict(
        lines=[asdict(x) for x in doctor.global_checks() + doctor.project_checks(root)],
        quotas=[
            dict(label=b.label(), remaining=b.remaining) for b in REGISTRY["agy"].usage() or []
        ],
        cooldowns=list(Health().entries()),
    )
