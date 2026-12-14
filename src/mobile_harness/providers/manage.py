"""Interactive and direct account switcher for `harness claude|codex|agy`."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import config
from ..config import toml_io
from ..config.schema import deep_merge
from ..core import flow
from ..core.tasks import TaskStore
from ..paths import ProjectPaths
from ..rules import generator
from ..setup.prompts import Prompter
from . import REGISTRY, profiles

CLI_DEFAULT_OPTION = "CLI default (no profile)"
SWITCH_PROJECT = "Switch this project's account"
SET_DEFAULT = "Change global default account"
ADD_ACCOUNT = "Add a new account"
LOGIN_ACCOUNT = "Sign in / switch login on an account"
REMOVE_ACCOUNT = "Remove a saved profile"
DONE = "Done"


def _active_task_state(root: Path) -> tuple[str | None, bool]:
    """Return (active_task_id, runner_is_alive) for a project root."""
    paths = ProjectPaths(root)
    if not paths.config.exists():
        return None, False
    store = TaskStore(paths)
    task = store.active()
    if task is None:
        return None, False
    try:
        h = flow.Harness.open(root, require_setup=False)
        return task.id, flow.runner_alive(h, task)
    except Exception:
        return task.id, False


def status_lines(provider: str, root: Path | None) -> list[str]:
    """Readable summary of saved global profiles and what this project uses."""
    global_cfg = config.load_global()
    paths = ProjectPaths(root) if root else None
    has_project = bool(paths and paths.config.exists())
    project_cfg = config.load_project(paths) if has_project and paths else {}
    effective_cfg = config.effective(global_cfg, project_cfg)

    saved = profiles.for_provider(global_cfg, provider)
    global_def = profiles.selected_id(global_cfg, provider)
    project_sel = (
        str((project_cfg.get("providers") or {}).get(provider, "") or "") if has_project else ""
    )
    eff_sel = profiles.selected_id(effective_cfg, provider)

    lines = [f"{provider} accounts ({len(saved)} saved):"]
    if not saved:
        st = profiles.auth_status(provider)
        lines.append(f"  (none saved yet; CLI default: {st.summary()})")
    else:
        for pid, prof in saved.items():
            st = profiles.auth_status(provider, prof.dir)
            mismatch = (
                st.logged_in is True
                and bool(prof.email)
                and bool(st.email)
                and prof.email.lower() != st.email.lower()
            )
            if st.logged_in is True and not mismatch:
                mark = "✓"
            elif st.logged_in is False or mismatch:
                mark = "✗"
            else:
                mark = "⚠"
            tags = []
            if pid == global_def:
                tags.append("global default")
            if has_project and pid == project_sel:
                tags.append("this project")
            elif has_project and pid == eff_sel and not project_sel:
                tags.append("active here")
            tag_str = f" [{', '.join(tags)}]" if tags else ""
            where = prof.dir or profiles.DEFAULT_DIR.get(provider, "")
            where_str = f" ({where})" if where else ""
            if mismatch:
                detail = f"signed in as {st.email}, expects {prof.email}"
            elif st.logged_in is True:
                if st.email:
                    detail = f"{st.email} ({st.method})" if st.method else st.email
                elif prof.email:
                    detail = f"{prof.email} ({st.method or 'signed in'})"
                else:
                    detail = st.summary()
            else:
                detail = st.summary()
                if prof.email:
                    detail = f"{prof.email} — {detail}"
            lines.append(f"  {mark} {pid}: {detail}{where_str}{tag_str}")

    if has_project and root is not None:
        if project_sel and project_sel in saved:
            active_desc = f"{saved[project_sel].label()} (set for this project)"
        elif eff_sel and eff_sel in saved:
            active_desc = f"{saved[eff_sel].label()} (inherited from global default)"
        else:
            active_desc = "CLI default (no profile)"
        lines.append(f"Project ({root.name}): {active_desc}")
    elif root is not None:
        lines.append(f"Project ({root.name}): not set up yet (managing global defaults)")
    else:
        lines.append("Not inside a project (managing global defaults).")
    return lines


def apply_use(
    provider: str,
    pid: str,
    *,
    root: Path | None,
    scope: str,
    say: Callable[[str], None] = print,
) -> bool:
    """Assign a saved profile to the current project or global default."""
    global_cfg = config.load_global()
    saved = profiles.for_provider(global_cfg, provider)
    if pid not in ("default", "none") and pid not in saved:
        say(f"No {provider} profile named {pid}. See: harness {provider}")
        return False

    if scope == "global":
        updated = deep_merge(global_cfg, {})
        updated.setdefault("providers", {})[provider] = "" if pid in ("default", "none") else pid
        config.save_global(updated)
        label = "CLI default" if pid in ("default", "none") else saved[pid].label()
        say(f"✓ Global default {provider} profile: {label}")
        return True

    if root is None:
        say("Run this inside your app's git repository (or pass --global).")
        return False
    paths = ProjectPaths(root)
    task_id, running = _active_task_state(root)
    if running:
        say(
            f"The team is actively running on task {task_id}. Wait for it to finish before "
            "switching accounts."
        )
        return False

    raw = toml_io.load(paths.config) if paths.config.exists() else {}
    section = dict(raw.get("providers", {})) if isinstance(raw.get("providers"), dict) else {}
    if pid == "default":
        section.pop(provider, None)
        if section:
            raw["providers"] = section
        else:
            raw.pop("providers", None)
        config.save_project(raw, paths)
        global_def = profiles.selected_id(global_cfg, provider)
        label = saved[global_def].label() if global_def in saved else "CLI default"
        say(f"✓ This project inherits the global {provider} profile ({label}).")
        if task_id:
            say(f"Note: task {task_id} is open; its next step will use {label}.")
        return True

    if pid == "none":
        section[provider] = ""
        raw["providers"] = section
        config.save_project(raw, paths)
        say(f"✓ This project uses the {provider} CLI default (no profile).")
        if task_id:
            say(f"Note: task {task_id} is open; its next step will use the {provider} CLI default.")
        return True

    section[provider] = pid
    raw["providers"] = section
    config.save_project(raw, paths)
    prof = saved[pid]
    say(f"✓ This project uses {provider} profile {prof.label()}.")
    if task_id:
        say(f"Note: task {task_id} is open; its next step will use {prof.label()}.")
    st = profiles.auth_status(provider, prof.dir)
    if st.logged_in is False:
        say(f"Note: not signed in yet. Run: {profiles.login_hint(provider, prof.dir)}")
    elif (
        st.logged_in is True and prof.email and st.email and prof.email.lower() != st.email.lower()
    ):
        say(
            f"Note: {provider} is signed in as {st.email}, while this project expects "
            f"{prof.email}. Run: {profiles.login_hint(provider, prof.dir, switch=True)}"
        )
    return True


def run_login(
    provider: str,
    profile_dir: str = "",
    *,
    email: str = "",
    switch: bool = False,
    say: Callable[[str], None] = print,
    runner: Callable[..., Any] = subprocess.run,
) -> bool:
    """Run the official CLI login (and optional logout first) attached to the user's terminal."""
    cli = REGISTRY.get(provider)
    exe = cli.executable() if cli is not None else None
    if not exe:
        say(f"{provider} is not installed.")
        return False

    env = dict(os.environ)
    var = profiles.ENV_VAR.get(provider)
    if var and profile_dir:
        expanded = str(Path(os.path.expanduser(profile_dir)).resolve())
        Path(expanded).mkdir(parents=True, exist_ok=True)
        env[var] = expanded

    commands: list[list[str]] = []
    if provider == "claude":
        if switch:
            commands.append([exe, "auth", "logout"])
        login_cmd = [exe, "auth", "login"]
        if email:
            login_cmd += ["--email", email]
        commands.append(login_cmd)
    elif provider in ("codex", "agy"):
        if switch:
            commands.append([exe, "logout"])
        commands.append([exe, "login"])
    else:
        return False

    if provider == "claude" and profile_dir:
        say(
            "Tip: if your default browser is already signed in to another Claude account, "
            "open the printed URL in Incognito or that account's Chrome profile."
        )
    for argv in commands:
        try:
            proc_result = runner(argv, env=env, check=False)
        except OSError as exc:
            say(f"Could not run {' '.join(argv)}: {exc}")
            return False
        if getattr(proc_result, "returncode", 1) != 0 and argv == commands[-1]:
            return False
    return True


def _add_flow(
    provider: str,
    p: Prompter,
    root: Path | None,
    runner: Callable[..., Any],
) -> None:
    global_cfg = config.load_global()
    saved = profiles.for_provider(global_cfg, provider)
    default_id = "work" if saved else "personal"
    pid = p.text(
        f"Short name for this {provider} account (e.g. personal, shipblu, work)", default_id
    )
    while not profiles.ID.match(pid):
        pid = p.text("Use lowercase letters, digits, - or _", default_id)

    dir_val = ""
    if provider in profiles.ENV_VAR:
        default_taken = any(not existing.dir for existing in saved.values())
        parent = profiles.PROFILE_PARENTS[provider]
        suggested = f"~/{parent}/{pid}" if default_taken else ""
        dir_val = p.text(
            f"Config folder for {profiles.ENV_VAR[provider]} (empty for CLI default)",
            suggested,
        ).strip()
        if dir_val:
            expanded = Path(os.path.expanduser(dir_val))
            expanded.mkdir(parents=True, exist_ok=True)
            if generator.hook_installed(provider):
                hook_path = generator.install_hook(provider, config_dir=expanded)
                p.say(f"  guard installed in {hook_path}")

    st = profiles.auth_status(provider, dir_val)
    if st.logged_in is not True and p.confirm(f"Sign in to this {provider} account now?", True):
        hint_email = ""
        if provider == "claude":
            hint_email = p.text(
                "Email hint for the login page (optional, Enter to skip)", ""
            ).strip()
        run_login(provider, dir_val, email=hint_email, say=p.say, runner=runner)
        st = profiles.auth_status(provider, dir_val)

    email_default = st.email
    if not email_default:
        prompt = (
            "Expected Google email for this agy profile"
            if provider == "agy"
            else f"Email label for this {provider} profile (optional, Enter to skip)"
        )
        typed = p.text(prompt, "").strip()
        email_default = typed if "@" in typed else ""
    else:
        p.say(f"  detected account: {email_default}")

    prof = profiles.Profile(provider, pid, dir_val, email_default)
    updated = deep_merge(global_cfg, {})
    updated.setdefault("provider_profiles", {}).setdefault(provider, {})[pid] = prof.to_cfg()
    problems = [
        msg
        for msg in profiles.problems(updated)
        if msg.startswith(f"provider_profiles.{provider}.{pid}")
    ]
    if problems:
        p.say("Not saved: " + "; ".join(problems))
        return
    config.save_global(updated)
    p.say(f"✓ Saved {provider} profile {prof.label()}")

    if (
        root is not None
        and ProjectPaths(root).config.exists()
        and p.confirm(f"Use {pid} in this project ({root.name}) now?", True)
    ):
        apply_use(provider, pid, root=root, scope="project", say=p.say)
    elif not profiles.selected_id(updated, provider) and p.confirm(
        f"Make {pid} the global default for {provider}?", True
    ):
        apply_use(provider, pid, root=root, scope="global", say=p.say)


def _login_flow(provider: str, p: Prompter, runner: Callable[..., Any]) -> None:
    global_cfg = config.load_global()
    saved = profiles.for_provider(global_cfg, provider)
    if not saved:
        return
    labels = {prof.label(): pid for pid, prof in saved.items()}
    chosen_label = p.choose(f"Which {provider} profile do you want to sign in?", list(labels))
    pid = labels[chosen_label]
    prof = saved[pid]
    st = profiles.auth_status(provider, prof.dir)
    switch = bool(st.logged_in is True)
    if switch and not p.confirm(
        f"{pid} is currently signed in ({st.summary()}). Log out and sign in again?", True
    ):
        return
    hint_email = ""
    if provider == "claude":
        hint_email = p.text(
            "Email hint for the login page (optional, Enter to skip)", prof.email
        ).strip()
    run_login(provider, prof.dir, email=hint_email, switch=switch, say=p.say, runner=runner)
    after = profiles.auth_status(provider, prof.dir)
    p.say(f"  status now: {after.summary()}")
    if after.logged_in is True and after.email and after.email.lower() != prof.email.lower():
        updated = deep_merge(global_cfg, {})
        updated.setdefault("provider_profiles", {}).setdefault(provider, {})[pid] = (
            profiles.Profile(provider, pid, prof.dir, after.email).to_cfg()
        )
        config.save_global(updated)
        p.say(f"✓ Updated {provider} profile {pid} email to {after.email}")


def _remove_flow(provider: str, p: Prompter) -> None:
    global_cfg = config.load_global()
    saved = profiles.for_provider(global_cfg, provider)
    if not saved:
        return
    labels = {prof.label(): pid for pid, prof in saved.items()}
    chosen_label = p.choose(f"Which {provider} profile do you want to remove?", list(labels))
    pid = labels[chosen_label]
    if not p.confirm(
        f"Remove {provider} profile {pid} from mobile-harness? (Files on disk are kept.)", False
    ):
        return
    updated = deep_merge(global_cfg, {})
    updated.setdefault("provider_profiles", {}).setdefault(provider, {}).pop(pid, None)
    if updated.get("providers", {}).get(provider) == pid:
        updated["providers"][provider] = ""
    config.save_global(updated)
    p.say(f"✓ Removed {provider} profile {pid}.")


def manage_provider(
    provider: str,
    p: Prompter,
    root: Path | None,
    *,
    runner: Callable[..., Any] = subprocess.run,
    back_label: str = DONE,
) -> int:
    """Interactive menu for `harness claude|codex|agy`."""
    while True:
        for line in status_lines(provider, root):
            p.say(line)
        p.say("")
        global_cfg = config.load_global()
        saved = profiles.for_provider(global_cfg, provider)
        has_project = bool(root and ProjectPaths(root).config.exists())

        options: list[str] = []
        if has_project and saved:
            options.append(SWITCH_PROJECT)
        if saved:
            options.append(SET_DEFAULT)
        options.append(ADD_ACCOUNT)
        if saved:
            options.append(LOGIN_ACCOUNT)
            options.append(REMOVE_ACCOUNT)
        options.append(back_label)

        choice = p.choose(f"Manage {provider}:", options, back_label)
        if choice == back_label:
            return 0
        if choice == SWITCH_PROJECT and root is not None:
            global_def = profiles.selected_id(global_cfg, provider)
            inherit = (
                f"Global default ({saved[global_def].label()})"
                if global_def and global_def in saved
                else CLI_DEFAULT_OPTION
            )
            labels = {prof.label(): pid for pid, prof in saved.items()}
            pick = p.choose(
                f"Which {provider} account should {root.name} use?",
                [*labels, inherit, CLI_DEFAULT_OPTION]
                if inherit != CLI_DEFAULT_OPTION
                else [*labels, CLI_DEFAULT_OPTION],
            )
            target = (
                "default"
                if pick == inherit and inherit != CLI_DEFAULT_OPTION
                else "none"
                if pick == CLI_DEFAULT_OPTION
                else labels[pick]
            )
            apply_use(provider, target, root=root, scope="project", say=p.say)
        elif choice == SET_DEFAULT:
            labels = {prof.label(): pid for pid, prof in saved.items()}
            pick = p.choose(f"Global default {provider} account:", [*labels, CLI_DEFAULT_OPTION])
            target = "none" if pick == CLI_DEFAULT_OPTION else labels[pick]
            apply_use(provider, target, root=root, scope="global", say=p.say)
        elif choice == ADD_ACCOUNT:
            _add_flow(provider, p, root, runner)
        elif choice == LOGIN_ACCOUNT:
            _login_flow(provider, p, runner)
        elif choice == REMOVE_ACCOUNT:
            _remove_flow(provider, p)
        p.say("")
