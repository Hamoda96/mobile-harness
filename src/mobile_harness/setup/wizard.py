"""The setup questions. Every answer can be changed later with `mobile-harness setup`
again or `mobile-harness config set`. There is no quick mode: each choice matters."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .. import (
    accounts,
    architecture,
    codemap,
    coexist,
    config,
    conventions,
    credstore,
    lsp,
    mcp,
    skills,
    testaccounts,
)
from .. import tickets as ticket_rules
from ..architecture import Report
from ..config.schema import (
    DEFAULT_DONE,
    DEFAULT_GLOBAL,
    DEFAULT_PROJECT,
    PROVIDERS,
    SIZES,
    TESTERS,
    deep_merge,
)
from ..core import snapshot
from ..mcp import connections as mcp_connections
from ..paths import ProjectPaths, global_config_path
from ..platforms.android import gates as android_gates
from ..platforms.android import project as android_project
from ..platforms.detect import detect
from ..platforms.flutter import project as flutter_project
from ..platforms.ios import project as ios_project
from ..platforms.ios import simulator as ios_simulator
from ..platforms.ios import stack as ios_stack
from ..platforms.react_native import project as rn_project
from ..providers import REGISTRY
from ..providers import models as provider_models
from ..providers import profiles as provider_profiles
from ..rules import generator
from ..scan import scan
from ..skills import install as skills_install
from ..sources import Sources
from .prompts import Prompter

OWN_PATTERN = "Keep the project's own pattern (no profile)"

ROLE_HELP = {
    "planner": "Planner (reads the code, asks questions, writes the plan)",
    "implementer": "Implementer (writes the code)",
    "qa": "QA (reviews the change; best from a different vendor than the Implementer)",
}


CLI_DEFAULT = "the CLI's default model"
OWN_IDENTITY = "None: the computer's own git name and email"
OTHER_LOGIN = "Another GitHub user"
NO_TICKETS = "No tickets for this project"
PASTE = "None: I paste tickets to the Lead"
NO_KEY = "No key (HTTPS, or your default SSH key)"
CLI_PROFILE_DEFAULT = "CLI default (no profile)"


def _pick_models(p: Prompter, cfg: dict[str, Any], provider: str, offered: list[str]) -> None:
    current = provider_models.allowed(cfg, provider)
    options = list(dict.fromkeys([*offered, *current]))
    if options:
        picked = p.pick_many(
            f"{provider}: which models may the Lead choose from, with a reason?",
            options,
            current or offered,
        )
    else:
        typed = p.text(
            f"{provider} did not list its models. Models the Lead may choose from "
            "(comma-separated, empty for none)",
            ", ".join(current),
        )
        picked = [name.strip() for name in typed.split(",") if name.strip()]
    cfg.setdefault("allowed_models", {})[provider] = picked
    table = cfg.setdefault("models", {}).setdefault(provider, {})
    for role, label in ROLE_HELP.items():
        sizes = table.setdefault(role, {})
        now = sizes.get("M") or CLI_DEFAULT
        answer = p.choose(
            f"{provider} as {label.split(' (')[0]}: which model by default?",
            [CLI_DEFAULT, *picked],
            now if now in picked else CLI_DEFAULT,
        )
        for size in SIZES:
            sizes[size] = "" if answer == CLI_DEFAULT else answer


def _models(p: Prompter, cfg: dict[str, Any], allowed: list[str]) -> None:
    p.say("Asking each CLI which models it offers...")
    offered = {name: provider_models.listed(name, refresh=True).models for name in allowed}
    how = p.choose(
        "Models: who picks?",
        ["we pick (recommended defaults, editable later)", "I pick each model"],
    )
    if how.startswith("I pick"):
        for provider in allowed:
            _pick_models(p, cfg, provider, offered[provider])
        p.say(
            "One model per role for every task size. Per size: mobile-harness config set "
            "models.<provider>.<role>.<S|M|L> <model>"
        )
    else:
        provider_models.apply_recommended(cfg, allowed)
    for provider in allowed:
        p.say(f"{provider}:\n" + "\n".join(provider_models.summary(cfg, provider)))


def _accounts(p: Prompter, cfg: dict[str, Any]) -> None:
    """GitHub accounts (for example personal and work). Tokens stay in gh, never here."""
    found = accounts.load(cfg)
    signed_in = accounts.gh_logins()
    if found:
        p.say("Your GitHub accounts: " + "; ".join(a.label() for a in found.values()))
    waiting = [login for login in signed_in if login not in {a.login for a in found.values()}]
    if waiting:
        p.say("gh is signed in as: " + ", ".join(waiting))
    question = "Add another GitHub account?" if found else "Add your GitHub account(s)?"
    default = bool(waiting)
    while p.confirm(f"{question} (each project then picks one)", default):
        login = p.choose("Which GitHub user?", [*waiting, OTHER_LOGIN]) if waiting else ""
        if not waiting or login == OTHER_LOGIN:
            login = p.text("GitHub user name")
        account_id = p.text("A short name for it (for example personal or work)", "personal")
        while not accounts.ID.match(account_id):
            account_id = p.text("Use lowercase letters, digits, - or _", "personal")
        first = not cfg.get("accounts")
        name = p.text("Name on commits", snapshot.global_git_value("user.name") if first else "")
        email = p.text("Email on commits", snapshot.global_git_value("user.email") if first else "")
        keys = accounts.ssh_keys()
        key = p.choose("SSH key for SSH remotes", [NO_KEY, *keys], NO_KEY) if keys else NO_KEY
        account = accounts.Account(
            account_id, login, name, email, "github.com", "" if key == NO_KEY else key
        )
        problems = accounts.problems({"accounts": {account_id: account.to_cfg()}})
        if problems:
            p.say("Not added: " + "; ".join(problems))
        else:
            cfg.setdefault("accounts", {})[account_id] = account.to_cfg()
            p.say(f"Added {account.label()}")
            if login not in signed_in:
                p.say("For HTTPS remotes, sign gh in to it too: gh auth login")
        waiting = [w for w in waiting if w != login]
        question, default = "Add another GitHub account?", bool(waiting)


def _provider_profiles(p: Prompter, cfg: dict[str, Any], allowed: list[str]) -> None:
    """Agent CLI accounts & profiles (saved globally; each project picks which to use)."""
    discovered = provider_profiles.discover(allowed)
    saved = provider_profiles.load_all(cfg)
    if not discovered and not any(saved.get(name) for name in allowed):
        return
    p.say("Agent CLI accounts & profiles (saved globally; each project picks which to use):")
    for provider in allowed:
        if saved.get(provider):
            p.say(
                f"  saved {provider}: "
                + "; ".join(prof.label() for prof in saved[provider].values())
            )
    unmatched: list[provider_profiles.Discovered] = []
    for item in discovered:
        where = item.dir or provider_profiles.DEFAULT_DIR.get(item.provider, "")
        where_note = f" ({where})" if where else ""
        p.say(f"  - {item.provider}{where_note}: {item.status.summary()}")
        if item.status.logged_in is False:
            p.say(f"      sign in: {provider_profiles.login_hint(item.provider, item.dir)}")
        already = any(
            (
                prof.dir == item.dir
                and (
                    not item.status.email
                    or not prof.email
                    or prof.email.lower() == item.status.email.lower()
                )
            )
            if prof.supports_dir
            else (bool(item.status.email) and prof.email.lower() == item.status.email.lower())
            for prof in saved.get(item.provider, {}).values()
        )
        if item.status.logged_in is True and not already:
            unmatched.append(item)

    if unmatched and p.confirm(
        "Confirm and save these signed-in account(s) as global profiles?", True
    ):
        for item in unmatched:
            who = item.status.email or item.status.method or "signed in"
            where = f", {item.dir}" if item.dir else ""
            if not p.confirm(f"Use {item.provider} ({who}{where})?", True):
                p.say(
                    f"  To switch accounts, run: "
                    f"{provider_profiles.login_hint(item.provider, item.dir, switch=True)}"
                )
                continue
            default_id = item.suggested_id if item.suggested_id != "default" else "personal"
            pid = p.text(
                f"Short name for this {item.provider} profile (e.g. personal or work)", default_id
            )
            while not provider_profiles.ID.match(pid):
                pid = p.text("Use lowercase letters, digits, - or _", default_id)
            email = item.status.email
            if not email:
                typed = p.text(
                    f"Email for this {item.provider} profile (optional, Enter to skip)", ""
                ).strip()
                email = typed if "@" in typed else ""
            prof = provider_profiles.Profile(item.provider, pid, item.dir, email)
            cfg.setdefault("provider_profiles", {}).setdefault(item.provider, {})[pid] = (
                prof.to_cfg()
            )
            p.say(f"  Saved {item.provider} profile {prof.label()}")

    while p.confirm("Add another agent CLI profile (e.g. work or personal)?", False):
        provider = p.choose("Which agent CLI?", allowed, allowed[0])
        pid = p.text(f"Short name for this {provider} profile (e.g. personal or work)", "work")
        while not provider_profiles.ID.match(pid):
            pid = p.text("Use lowercase letters, digits, - or _", "work")
        dir_val = ""
        if provider in provider_profiles.ENV_VAR:
            parent = provider_profiles.PROFILE_PARENTS[provider]
            dir_val = p.text(
                f"Config folder for {provider_profiles.ENV_VAR[provider]} (empty for CLI default)",
                f"~/{parent}/{pid}",
            ).strip()
        status = provider_profiles.auth_status(provider, dir_val)
        email_prompt = (
            "Expected Google email for this agy profile"
            if provider == "agy"
            else f"Email for this {provider} profile (optional)"
        )
        email = p.text(email_prompt, status.email).strip()
        prof = provider_profiles.Profile(provider, pid, dir_val, email)
        trial = deep_merge(cfg, {})
        trial.setdefault("provider_profiles", {}).setdefault(provider, {})[pid] = prof.to_cfg()
        problems = [
            msg
            for msg in provider_profiles.problems(trial)
            if msg.startswith(f"provider_profiles.{provider}.{pid}")
        ]
        if problems:
            p.say("Not added: " + "; ".join(problems))
            continue
        cfg.setdefault("provider_profiles", {}).setdefault(provider, {})[pid] = prof.to_cfg()
        p.say(f"  Added {provider} profile {prof.label()}")
        if status.logged_in is False:
            p.say(f"  Sign in with: {provider_profiles.login_hint(provider, dir_val)}")
        elif provider == "agy" and status.email and email and status.email.lower() != email.lower():
            p.say(
                f"  Note: agy is currently signed in as {status.email}. "
                f"Switch before running with this profile: agy logout && agy login"
            )

    all_saved = provider_profiles.load_all(cfg)
    selected_defaults = cfg.setdefault("providers", {})
    for provider in allowed:
        profs = all_saved.get(provider, {})
        if not profs:
            continue
        current = str(selected_defaults.get(provider, "") or "")
        if len(profs) == 1 and not current:
            selected_defaults[provider] = next(iter(profs))
            continue
        if len(profs) > 1:
            labels = {prof.label(): pid for pid, prof in profs.items()}
            by_id = {pid: label for label, pid in labels.items()}
            pick = p.choose(
                f"Default {provider} profile (each project can override it)?",
                [*labels, CLI_PROFILE_DEFAULT],
                by_id.get(current, CLI_PROFILE_DEFAULT),
            )
            selected_defaults[provider] = "" if pick == CLI_PROFILE_DEFAULT else labels[pick]


def _connections(p: Prompter, cfg: dict[str, Any]) -> None:
    """Bring in the MCP servers you already set up in one agent CLI, for all three."""
    found = [f for f in mcp_connections.discover(have=mcp_connections.load(cfg)) if not f.problem]
    if not found:
        return
    p.say("MCP servers you set up in your agent CLIs (one definition can serve all three):")
    for item in found:
        p.say(f"  - {item.conn.name} (from {', '.join(item.where)}): {item.shown()}")
    if not credstore.backend() and any(f.secrets for f in found):
        p.say("No credential store here, so servers with secrets stay out.")
        found = [f for f in found if not f.secrets]
    if not found:
        return
    names = [f.conn.name for f in found]
    picked = p.pick_many(
        f"Import which ones? Secrets go to {credstore.describe()}, never to a file.", names, names
    )
    for item in found:
        if item.conn.name not in picked:
            continue
        try:
            conn = mcp_connections.save_secrets(item)
        except credstore.StoreError as exc:
            p.say(f"  {item.conn.name}: not imported, {exc}")
            continue
        cfg.setdefault("connections", {})[conn.name] = conn.to_cfg()
        p.say(f"  imported {conn.name}")
    p.say("Each project picks the ones its agents use (mobile-harness mcp add <name>).")


def setup_global(p: Prompter) -> dict[str, Any]:
    cfg = config.load_global() if global_config_path().exists() else deep_merge(DEFAULT_GLOBAL, {})
    p.say("mobile-harness global setup. This runs once per machine.\n")

    installed = [name for name, provider in REGISTRY.items() if provider.executable()]
    p.say("Agent CLIs found: " + (", ".join(installed) or "none"))
    if not installed:
        p.say("Install at least one of: Claude Code (claude), Codex (codex), Antigravity (agy).")
    allowed = p.order("Which agent CLIs may mobile-harness use?", PROVIDERS, installed or PROVIDERS)
    cfg["privacy"]["allowed_providers"] = allowed

    lead = cfg["lead"]
    lead["provider"] = p.choose(
        "Which CLI do you talk to (the Lead)?",
        allowed,
        lead["provider"] if lead["provider"] in allowed else allowed[0],
    )
    lead["name"] = p.text("What should the Lead be called?", lead.get("name", "Lead"))
    lead["language"] = p.text(
        "Which language should the Lead reply in? (for example: English, or Egyptian Arabic "
        "with English technical terms)",
        lead.get("language", "English"),
    )

    for role, label in ROLE_HELP.items():
        default = [n for n in cfg["roles"][role]["providers"] if n in allowed] or allowed
        cfg["roles"][role]["providers"] = p.order(f"{label}: providers in order", allowed, default)

    _models(p, cfg, allowed)

    cfg["device"]["tester"] = p.choose(
        "Who tests a finished change on a device? (user: you; agent: an agent tries each "
        "change through agent-device and shows screenshots; both: you, and an agent when "
        "you ask; checks_only: nobody)",
        list(TESTERS),
        cfg["device"]["tester"],
    )
    cfg["git"]["allow_commit"] = p.confirm(
        "May the harness commit a finished task after you approve it?",
        cfg["git"]["allow_commit"],
    )
    cfg["git"]["allow_push"] = p.confirm(
        "May the harness push after you approve it in your terminal?", cfg["git"]["allow_push"]
    )
    _accounts(p, cfg)
    _provider_profiles(p, cfg, allowed)
    _connections(p, cfg)
    cfg["debug"]["enabled"] = p.confirm(
        "Keep a local debug log (secrets removed, deleted after 14 days)?",
        cfg["debug"]["enabled"],
    )
    problems = config.validate(cfg)
    if problems:
        p.say("These settings need a fix:\n- " + "\n- ".join(problems))
    for note in config.warnings(cfg):
        p.say(f"Note: {note}")
    config.save_global(cfg)
    p.say(f"Saved {global_config_path()}")

    for name in allowed:
        target = generator.hook_files()[name]
        extra_dirs = provider_profiles.profile_dirs(cfg, name)
        extra_note = f" and {len(extra_dirs)} profile folder(s)" if extra_dirs else ""
        if p.confirm(
            f"Install the safety guard in {name}? "
            f"It edits {target}{extra_note} (a backup is kept).",
            True,
        ):
            try:
                generator.install_hook(name)
                p.say(f"  guard installed for {name}")
                for pid, prof_dir in extra_dirs:
                    prof_target = generator.install_hook(name, config_dir=prof_dir)
                    p.say(f"  guard installed for {name} ({pid}): {prof_target}")
            except (OSError, ValueError) as exc:
                p.say(f"  could not edit {target}: {exc}")
    if "codex" in allowed:
        p.say(
            "Codex runs hooks only after you trust them once: open `codex`, run /hooks, "
            "and trust the mobile-harness hook."
        )
    return cfg


def _other_setups(p: Prompter, root: Path, cfg: dict[str, Any], lead: str) -> None:
    """Show other agent setups and, if the old kit would block agy, let the user decide."""
    found = coexist.detect(root)
    for line in coexist.describe(found):
        p.say(line)
    if not found.blocks_agy():
        return
    allowed = cfg["privacy"]["allowed_providers"]
    if "agy" not in allowed:
        p.say("agy is not used in this project, so the kit's agy hooks do not get in its way.")
        return
    guarded = generator.hook_installed("agy")
    options = []
    if len(allowed) > 1:
        options.append(coexist.KEEP)
    if guarded:
        options.append(coexist.PAUSE)
    options.append(coexist.LEAVE)
    if not guarded:
        p.say(
            "Pausing the kit's hooks needs the mobile-harness guard in agy first, so agy is never "
            "left without one: `mobile-harness rules sync --hooks`, then "
            "`mobile-harness coexist pause`."
        )
    choice = p.choose("What should mobile-harness do about the kit?", options, options[0])
    if choice == coexist.KEEP:
        cfg["privacy"]["allowed_providers"] = [name for name in allowed if name != "agy"]
        p.say("agy will not be used in this project. Nothing of the kit was changed.")
        if lead == "agy":
            p.say("Your Lead is agy: in this project, talk to Claude or Codex instead.")
    elif choice == coexist.PAUSE:
        paused = coexist.pause_kit_hooks(root)
        p.say(
            f"Paused the kit's agy hooks: {', '.join(paused) or 'none were on'}. The kit's own "
            "doctor may report .agents/hooks.json as edited. Undo: `mobile-harness coexist "
            "resume`."
        )
    else:
        p.say("Left as it is. `mobile-harness doctor` will remind you that agy is blocked here.")


def _profile_choice(
    p: Prompter, report: Report, question: str, ordered: list[str], default: str
) -> str:
    """Ask the user to pick a profile id (or the project's own pattern)."""
    labels: dict[str, str] = {}
    for key in ordered:
        if key == architecture.EXISTING:
            labels[OWN_PATTERN] = key
            continue
        profile = architecture.get(report.platform, key)
        if profile is not None:
            mark = " (recommended for new projects)" if profile.recommended else ""
            labels[f"{profile.name}{mark}: {profile.summary}"] = key
    by_key = {key: label for label, key in labels.items()}
    answer = p.choose(question, list(labels), by_key.get(default, next(iter(labels))))
    return labels[answer]


def ask_architecture(p: Prompter, report: Report, current: str | None = None) -> str:
    """The architecture for new code on one platform: a profile id or EXISTING."""
    ids = [profile.id for profile in architecture.for_platform(report.platform)]
    found = [key for key in report.ranked() if key in ids]
    others = [key for key in report.ranked() if key not in ids]
    question = "Which pattern should new code follow?"
    status = report.status
    if status == architecture.CLEAN and report.dominant:
        name = report.label(report.dominant)
        if current in (None, report.dominant) and p.confirm(
            f"New code follows {name}, like the existing code. OK?", True
        ):
            return report.dominant
        return _profile_choice(
            p, report, question, [*ids, architecture.EXISTING], current or report.dominant
        )
    if status == architecture.NEW:
        recommended = architecture.recommended(report.platform)
        return _profile_choice(
            p,
            report,
            "This looks like a new project. Which architecture should it use?",
            ids,
            current or (recommended.id if recommended else ids[0]),
        )
    if status == architecture.MIXED:
        p.say("Old code keeps its own style either way. This choice is for new code only.")
        ordered = [*found, *[i for i in ids if i not in found], architecture.EXISTING]
        default = report.dominant if report.dominant in found else architecture.EXISTING
        return _profile_choice(p, report, question, ordered, current or default)
    if status == architecture.OTHER:
        p.say(f"Most of it uses {others[0]}, which has no profile here.")
    else:
        p.say("No known pattern was found, so the agents will copy the nearest existing code.")
    return _profile_choice(
        p, report, question, [architecture.EXISTING, *ids], current or architecture.EXISTING
    )


def _architecture(p: Prompter, root: Path, cfg: dict[str, Any], platforms: list[str]) -> None:
    reports = architecture.analyze(root, platforms, Sources(root))
    table = cfg.setdefault("architecture", {})
    kmp = reports.get("kmp")
    for platform, report in reports.items():
        label = architecture.LABEL[platform]
        if platform == "ios" and kmp and kmp.dominant in ("shared-ui", "shared-logic"):
            p.say(f"{label}: the shared Kotlin code decides the architecture, so no question here.")
            continue
        p.say(f"\n{label} architecture: {report.found()}")
        for note in report.notes:
            p.say(f"  - {note}")
        table[platform] = ask_architecture(p, report, table.get(platform))


def _ios(p: Prompter, root: Path, cfg: dict[str, Any]) -> None:
    """Which scheme the iOS checks use, and what the project file means for agents."""
    project = ios_project.load(root)
    if project is None:
        return
    ios = cfg.setdefault("ios", {})
    if project.targets:
        p.say(ios_stack.project_file_line(project).removeprefix("- ").removesuffix(" [detected]"))
    names = project.scheme_names()
    if len(names) > 1:
        current = ios.get("scheme") or getattr(project.scheme(), "name", names[0])
        ios["scheme"] = p.choose(
            "Which scheme should iOS checks build and test?",
            names,
            current if current in names else names[0],
        )
    elif names:
        ios["scheme"] = names[0]
    if not ios_simulator.on_mac():
        p.say("iOS checks need a Mac with Xcode; on this computer they are skipped.")
        return
    chosen = ios_simulator.choose(ios_simulator.available(), str(ios.get("simulator") or ""))
    if chosen is None:
        p.say("No iOS simulator found. Add one in Xcode > Settings > Components.")
    else:
        p.say(
            f"iOS checks run on the {chosen.label} simulator. To change it: "
            'mobile-harness config set ios.simulator "<name>" --scope project'
        )


def _flutter(p: Prompter, root: Path, cfg: dict[str, Any]) -> None:
    """Which Flutter SDK the checks use, and the translations the app already has."""
    project = flutter_project.load(root)
    if project is None:
        return
    pinned = flutter_project.fvm_version(root)
    sdk = flutter_project.find_sdk(root)
    if sdk is None:
        pins = f" (the project pins {pinned} with FVM)" if pinned else ""
        p.say(
            f"Flutter was not found on this computer{pins}. The checks need it: install it, "
            "then run mobile-harness doctor."
        )
    else:
        version = flutter_project.sdk_version(sdk)
        p.say(
            f"Flutter checks use {f'Flutter {version}, ' if version else ''}{sdk.label}: dart "
            "analyze, dart format on changed files, and the tests the change reaches. Golden "
            "image differences are shown, never enforced."
        )
    locales = sorted(
        {
            locale
            for path in Sources(root).paths(".arb")
            if (locale := flutter_project.arb_locale(path.rsplit("/", 1)[-1]))
        }
    )
    if len(locales) > 1:
        cfg["locales"]["supported"] = ["en", *[loc for loc in locales if loc != "en"]]
        p.say(f"Translations found: {', '.join(locales)}. New strings must exist in each.")


def _react_native(p: Prompter, root: Path, cfg: dict[str, Any]) -> None:
    """Which JavaScript tools the checks use, and the translations the app already has."""
    project = rn_project.load(root)
    if project is None:
        return
    tools = [
        name
        for name, on in (
            ("tsc", project.typescript),
            ("ESLint", project.eslint),
            ("Prettier", project.prettier),
            ("Jest", project.jest),
        )
        if on
    ]
    if rn_project.node() is None:
        p.say(
            "Node.js was not found on this computer. The checks need it: install it, then run "
            "mobile-harness doctor."
        )
    elif tools:
        p.say(
            f"React Native checks use the project's own {', '.join(tools)} from node_modules "
            "(never downloaded), on the files a change touches and the tests related to it."
        )
    else:
        p.say(
            "This project sets up no TypeScript, ESLint, Prettier or Jest: only native builds "
            "are checked."
        )
    if project.cng:
        p.say(
            "Expo prebuild makes android/ and ios/: agents change app.json and config plugins "
            "instead."
        )
    groups = rn_project.translation_files(rn_project.walk_json(root))
    locales = sorted({rn_project.locale_of(path) for files in groups.values() for path in files})
    if len(locales) > 1:
        english = [loc for loc in locales if loc.split("-")[0].split("_")[0] == "en"]
        first = "en" if "en" in locales else english[0]
        cfg["locales"]["supported"] = [first, *[loc for loc in locales if loc != first]]
        p.say(f"Translations found: {', '.join(locales)}. New strings must exist in each.")


def _device(p: Prompter, cfg: dict[str, Any], *, android: bool, ios: bool) -> None:
    """The opt-in smoke launch and crash capture: zero tokens, off unless the user says yes."""
    ios = ios and ios_simulator.on_mac()
    if not (android or ios):
        return
    where = " and ".join(
        place
        for place, on in (
            ("your connected Android device or emulator", android),
            ("the iOS simulator", ios),
        )
        if on
    )
    device = cfg.setdefault("device", {})
    device["smoke_launch"] = p.confirm(
        f"After the checks pass, install the app on {where}, open it and look for a crash? "
        "(zero tokens)",
        bool(device.get("smoke_launch", False)),
    )
    simulators = " (iOS: crashes on the simulators of this Mac)" if ios else ""
    device["crash_capture"] = p.confirm(
        f"While you test a finished change, collect the app's crashes for the report?{simulators}",
        bool(device.get("crash_capture", False)),
    )


def _skills(p: Prompter, root: Path, cfg: dict[str, Any]) -> None:
    """Offer the official skills that fit the project: reviewed, pinned and checked."""
    found = skills.plan(root, cfg["project"]["platforms"])
    if not found.missing:
        return
    p.say(
        "Agent skills fit this project (official or well known, each pinned to a reviewed version):"
    )
    for skill in found.missing:
        p.say(f"  - {skill.label}: {skill.about}")
    later = "Later: mobile-harness skills add --recommended"
    problem = skills_install.node_problem()
    if problem:
        p.say(f"Skipped: {problem}. {later}")
        return
    if not p.confirm("Install them for this project's agent CLIs? (telemetry off)", True):
        p.say(later)
        return
    providers = cfg.get("privacy", {}).get("allowed_providers", list(PROVIDERS))
    outcome = skills_install.add(root, found.missing, providers)
    if outcome.installed:
        p.say(f"Installed and checked: {', '.join(outcome.installed)}")
    for name, why in outcome.failed.items():
        p.say(f"Not installed: {name}, {why}")


def _code_map(p: Prompter, root: Path, cfg: dict[str, Any]) -> None:
    """Offer the code map: Graphify, on this computer, from the code only, with no AI."""
    p.say(
        "The code map: Graphify (Apache-2.0) builds a graph of your code on this computer, "
        "from the code only, with no AI and no network. The team asks it where code is, so "
        "it reads fewer files."
    )
    have = codemap.executable() is not None
    later = "Later: mobile-harness map on"
    if not have and codemap.install_argv() is None:
        p.say(f"Skipped: installing Graphify needs uv or pipx. {later}")
        return
    question = "Turn it on?" if have else f"Install Graphify {codemap.VERSION} and turn it on?"
    if not p.confirm(question, True):
        p.say(later)
        return
    if not have:
        ok, message = codemap.install()
        p.say(message)
        if not ok:
            p.say(later)
            return
    result = codemap.build(root)
    p.say(f"Code map {result.message}" if result.ok else f"{result.message} {later}")
    if result.ok:
        cfg.setdefault("map", {})["enabled"] = True


def _code_intelligence(p: Prompter, root: Path, cfg: dict[str, Any]) -> None:
    """Offer Claude Code's language server plugins whose server is on this computer."""
    providers = cfg.get("privacy", {}).get("allowed_providers", list(PROVIDERS))
    if "claude" not in providers or lsp.claude() is None:
        return
    have = lsp.installed(root) or {}
    for plugin in lsp.for_platforms(cfg["project"]["platforms"]):
        if plugin.name in have:
            continue
        if not lsp.server_found(plugin):
            p.say(
                f"For Claude to see {plugin.language} errors after each edit: install "
                f"`{plugin.server}` ({plugin.get_server}), then: mobile-harness lsp add "
                f"{plugin.name}"
            )
            continue
        caution = f" {plugin.caution}" if plugin.caution else ""
        question = f"Add {plugin.name} for Claude Code? {lsp.benefit(plugin)}.{caution}"
        if not p.confirm(question, not plugin.caution):
            continue
        ok, message = lsp.add(root, [plugin])[plugin.name]
        p.say(f"{'Added' if ok else 'Not added'}: {plugin.name} ({message})")


def _mcp(p: Prompter, root: Path, cfg: dict[str, Any]) -> None:
    """Offer the core MCP servers for the platforms, written for every allowed CLI."""
    providers = cfg.get("privacy", {}).get("allowed_providers", list(PROVIDERS))
    _catalog_servers(p, root, cfg, providers)
    _own_servers(p, root, providers)


def _own_servers(p: Prompter, root: Path, providers: list[str]) -> None:
    """Offer your connections; none is on by default: each project chooses."""
    own = mcp.user_connections()
    present = {name for cli in providers if cli in mcp.FILES for name in mcp.servers_in(root, cli)}
    names = [name for name in own if name not in present]
    if not names:
        return
    picked = p.pick_many(
        "Your connections: which ones should this project's agents use?", names, []
    )
    if not picked:
        return
    try:
        changes = mcp.plan(root, [own[name].server() for name in picked], [], providers)
    except mcp.McpError as exc:
        p.say(f"Skipped: {exc} Later: mobile-harness mcp add <name>")
        return
    mcp.apply(root, changes)
    for change in changes:
        if change.added:
            p.say(f"  {change.rel}: added {', '.join(change.added)}")


def _catalog_servers(p: Prompter, root: Path, cfg: dict[str, Any], providers: list[str]) -> None:
    offered = mcp.recommended(root, cfg["project"]["platforms"], providers)
    if not offered:
        return
    p.say("MCP servers fit this project (official, pinned, telemetry off):")
    for server in offered:
        p.say("\n".join(mcp.preview(server)))
    later = "Later: mobile-harness mcp add --recommended"
    if not p.confirm(f"Add them for {', '.join(providers)}? Devices still ask you first.", True):
        p.say(later)
        return
    try:
        changes = mcp.plan(root, offered, [], providers)
    except mcp.McpError as exc:
        p.say(f"Skipped: {exc} {later}")
        return
    mcp.apply(root, changes)
    for change in changes:
        if change.added:
            p.say(f"  {change.rel}: added {', '.join(change.added)}")


def _test_accounts(p: Prompter, root: Path) -> None:
    """A login on a test server for agent device tests; the password goes to the keychain."""
    if not mcp.device_test_clis(root) or not credstore.backend():
        return
    if testaccounts.load(root):
        p.say("\n".join(testaccounts.describe(root)))
        return
    if not p.confirm(
        "Does the app need a login to try a change? Add a test account for agent device tests "
        "(on a test server, never a real person's account)?",
        False,
    ):
        return
    name = p.text("A short name for it", "qa")
    username = p.text("User name")
    note = p.text("What is it for? (optional, e.g. a premium user on staging)")
    secret = p.secret("Password (hidden; agents never see it)")
    try:
        testaccounts.save(root, testaccounts.TestAccount(name, username, note), secret)
    except (testaccounts.AccountError, credstore.StoreError) as exc:
        p.say(f"Not saved: {exc} Later: mobile-harness test-accounts add {name}")
        return
    p.say(f"Saved {name}; its password is in {credstore.describe()}.")
    try:
        changes = mcp.harness_server_changes(root)
    except mcp.McpError as exc:
        p.say(f"The tester cannot log in yet: {exc}")
        return
    mcp.apply(root, changes)
    for change in changes:
        p.say(f"  {change.rel}: added {', '.join(change.added)} (it types the password)")


def _account(p: Prompter, root: Path, cfg: dict[str, Any], global_cfg: dict[str, Any]) -> None:
    """Which GitHub account this project uses: its name, email and key, in .git/config."""
    found = accounts.load(global_cfg)
    if not found:
        return
    where = accounts.remote(root)
    current = accounts.chosen_id(root, cfg)
    owner = where.owner.lower() if where else ""
    suggested = current or next((a.id for a in found.values() if a.login.lower() == owner), "")
    remote_text = f" (remote: {where.host}/{where.path})" if where else ""
    pick = p.choose(
        f"Which GitHub account does this project use?{remote_text}",
        [*found, OWN_IDENTITY],
        suggested if suggested in found else OWN_IDENTITY,
    )
    account = found.get(pick)
    chosen = accounts.plan(root, account)
    for note in chosen.notes:
        p.say(f"Note: {note}")
    if chosen.changes:
        p.say("This repository's git config (.git/config) changes:")
        for line in chosen.lines():
            p.say(line)
        if not p.confirm("Change it? (a backup is kept)", True):
            p.say("Later: mobile-harness account use <id>")
            return
    accounts.apply(root, chosen)
    cfg.setdefault("git", {})["account"] = account.id if account else ""


def _project_profiles(p: Prompter, cfg: dict[str, Any], global_cfg: dict[str, Any]) -> None:
    """Which global agent CLI profile each allowed provider uses in this project."""
    allowed = cfg.get("privacy", {}).get("allowed_providers", list(PROVIDERS))
    all_saved = provider_profiles.load_all(global_cfg)
    for provider in allowed:
        available = all_saved.get(provider, {})
        if not available:
            continue
        global_default = provider_profiles.selected_id(global_cfg, provider)
        inherit_label = (
            f"Global default ({available[global_default].label()})"
            if global_default and global_default in available
            else CLI_PROFILE_DEFAULT
        )
        labels = {prof.label(): pid for pid, prof in available.items()}
        by_id = {pid: label for label, pid in labels.items()}
        current = str((cfg.get("providers") or {}).get(provider, "") or "")
        default_choice = by_id.get(current, inherit_label)
        pick = p.choose(
            f"Which {provider} profile should this project use?",
            [*labels, inherit_label],
            default_choice,
        )
        section = cfg.setdefault("providers", {})
        if pick == inherit_label:
            section.pop(provider, None)
            if not section:
                cfg.pop("providers", None)
            chosen_id = global_default
        else:
            chosen_id = labels[pick]
            section[provider] = chosen_id
        if chosen_id and chosen_id in available:
            prof = available[chosen_id]
            status = provider_profiles.auth_status(provider, prof.dir)
            if status.logged_in is False:
                p.say(
                    f"  Note: {provider} profile {prof.id} is not signed in yet. "
                    f"Run: {provider_profiles.login_hint(provider, prof.dir)}"
                )
            elif (
                status.logged_in is True
                and prof.email
                and status.email
                and prof.email.lower() != status.email.lower()
            ):
                p.say(
                    f"  Note: {provider} is currently signed in as {status.email}, while "
                    f"profile {prof.id} expects {prof.email}. "
                    f"Run: {provider_profiles.login_hint(provider, prof.dir, switch=True)}"
                )


def _ticket_server(
    p: Prompter,
    root: Path,
    tool: str,
    current: str,
    global_cfg: dict[str, Any],
    providers: list[str],
) -> str:
    """The MCP server the Lead reads tickets with: added to the project when needed."""
    present = ticket_rules.project_servers(root, providers)
    known = {name: mcp.find(name) for name in present}
    # The project's own servers and trackers, not the catalog's build or docs servers.
    options = [n for n, server in known.items() if server is None or server.tracker]
    official = ticket_rules.OFFICIAL.get(tool, "")
    if official and official not in {s.name for s in known.values() if s is not None}:
        options.insert(0, official)
    options += [name for name in mcp.user_connections(global_cfg) if name not in options]
    hinted = [n for n in options if ticket_rules.tool_of(n, present.get(n, "")) == tool]
    default = current if current in options else (hinted or options or [PASTE])[0]
    name = ticket_rules.label(tool)
    pick = p.choose(f"Which MCP server reads your {name} tickets?", [*options, PASTE], default)
    if pick == PASTE:
        return ""
    if pick in present:
        return pick
    server = mcp.lookup(pick, global_cfg)
    if server is None:
        return pick
    p.say("\n".join(mcp.preview(server)))
    later = f"Later: mobile-harness mcp add {pick}"
    if not p.confirm(f"Add it for {', '.join(providers)}? Each change to a ticket asks you.", True):
        p.say(later)
        return pick
    try:
        changes = mcp.plan(root, [server], [], providers)
    except mcp.McpError as exc:
        p.say(f"Skipped: {exc} {later}")
        return pick
    mcp.apply(root, changes)
    for change in changes:
        if change.added:
            p.say(f"  {change.rel}: added {', '.join(change.added)}")
    if hint := mcp.sign_in_hint(server):
        p.say(hint)
    return pick


def _tickets(p: Prompter, root: Path, cfg: dict[str, Any], global_cfg: dict[str, Any]) -> None:
    """Where this project's tickets are, which server reads them, and their language."""
    found = ticket_rules.settings(cfg)
    providers = cfg.get("privacy", {}).get("allowed_providers", list(PROVIDERS))
    guessed, guessed_server = ticket_rules.guess(root, global_cfg, providers)
    tool = found["tool"] or guessed
    labels = {ticket_rules.label(t): t for t in ticket_rules.TOOLS}
    default = ticket_rules.label(tool) if tool in ticket_rules.TOOLS else NO_TICKETS
    pick = p.choose("Where are this project's tickets?", [*labels, NO_TICKETS], default)
    section = cfg.setdefault("tickets", {})
    section["tool"] = labels.get(pick, "")
    if not section["tool"]:
        section["server"] = ""
        return
    if section["tool"] == "github":
        section["server"] = section["key"] = ""  # GitHub issues are #123
    else:
        current = found["server"] if found["tool"] == section["tool"] else ""
        if not current and guessed == section["tool"]:
            current = guessed_server
        section["server"] = _ticket_server(p, root, section["tool"], current, global_cfg, providers)
        key = found["key"] or conventions.detect(root).ticket_prefix or ""
        typed = p.text("Ticket keys start with (like SR in SR-123; empty if none)", key)
        section["key"] = typed.strip().upper()
        if section["key"] and not ticket_rules.KEY.match(section["key"]):
            p.say(f"Not a ticket key: {section['key']}. Later: mobile-harness tickets set --key")
            section["key"] = ""
    options = list(ticket_rules.LANGUAGES.values())
    now = ticket_rules.LANGUAGES.get(found["language"], options[0])
    language = p.choose("Which language are tickets written in?", options, now)
    section["language"] = next(k for k, v in ticket_rules.LANGUAGES.items() if v == language)
    if section["language"] in ("mixed", "native"):
        section["native"] = p.text("Which other language? (like Arabic)", found["native"]).strip()
        if not section["native"]:
            p.say("No language named, so tickets stay in English.")
            section["language"] = "english"
    elif section["language"] == "custom":
        section["custom"] = p.text("Your rule, in one line", found["custom"]).strip()
        if not section["custom"]:
            p.say("No rule written, so tickets stay in English.")
            section["language"] = "english"
    if ticket_rules.reader(ticket_rules.settings(cfg)):
        p.say(
            "The Lead learns how your tickets are written from the last 10, and saves it "
            "only with your OK. Every change to a ticket asks you first."
        )


def setup_project(p: Prompter, root: Path) -> dict[str, Any]:
    paths = ProjectPaths(root)
    existing = config.load_project(paths) if paths.config.exists() else {}
    cfg = deep_merge(DEFAULT_PROJECT, existing)
    p.say(f"mobile-harness project setup for {root}\n")

    detection = detect(root)
    for platform, evidence in detection.evidence.items():
        p.say(f"Found {platform}: {'; '.join(evidence)}")
    platforms = detection.platforms
    if not platforms:
        p.say("No mobile platform found. v0.1 supports Android end to end.")
    cfg["project"]["platforms"] = platforms
    _architecture(p, root, cfg, platforms)

    project = android_project.load(root) if "android" in platforms else None
    if "android" in platforms:
        flavors = sorted(
            {f for m in (project.modules.values() if project else []) for f in m.flavors}
        )
        if flavors:
            variants = [f"{flavor}Debug" for flavor in flavors]
            cfg["project"]["variant"] = p.choose(
                "Which build variant should checks use?", variants, variants[0]
            )
        else:
            cfg["project"]["variant"] = p.text("Which build type should checks use?", "debug")
        locales = android_project.translation_locales(root)
        cfg["locales"]["supported"] = ["en", *[loc for loc in locales if loc != "en"]]
        if locales:
            p.say(f"Translations found: {', '.join(locales)}. New strings must exist in each.")

    cfg["project"]["backend_env"] = p.text(
        "Which backend should agents use when they run the app? (never production)",
        cfg["project"].get("backend_env", "staging"),
    )
    done = list(DEFAULT_DONE)
    linters = ["Android Lint"] if "android" in platforms else []
    if "ios" in platforms and (root / ".swiftlint.yml").exists():
        linters.append("SwiftLint")
    if "flutter" in platforms:
        linters.append("the Dart lints (on the lines a change adds)")
    if "react-native" in platforms and (rn := rn_project.load(root)) and rn.eslint:
        linters.append("ESLint (on the lines a change adds)")
    slower = " (slower, catches more)" if "android" in platforms else ""
    if linters and not p.confirm(f"Run {' and '.join(linters)} in the checks?{slower}", True):
        done.remove("lint")
    cfg["checks"]["definition_of_done"] = done
    if "android" in platforms and project is not None:
        for line in android_gates.describe(android_gates.find(project)):
            p.say(line)

    if "ios" in platforms:
        _ios(p, root, cfg)
    if "flutter" in platforms:
        _flutter(p, root, cfg)
    if "react-native" in platforms:
        _react_native(p, root, cfg)
    _device(p, cfg, android="android" in platforms and project is not None, ios="ios" in platforms)

    global_cfg = config.load_global()
    allowed = global_cfg.get("privacy", {}).get("allowed_providers", list(PROVIDERS))
    if p.confirm(f"May all of these see this project's code: {', '.join(allowed)}?", True):
        cfg.setdefault("privacy", {})["allowed_providers"] = allowed
    else:
        cfg.setdefault("privacy", {})["allowed_providers"] = p.order(
            "Which ones may?", allowed, allowed[:1]
        )

    _account(p, root, cfg, global_cfg)
    _project_profiles(p, cfg, global_cfg)
    _other_setups(p, root, cfg, global_cfg.get("lead", {}).get("provider", ""))

    paths.ensure()
    snapshot.ensure_excluded(root)
    config.save_project(cfg, paths)
    p.say(f"Saved {paths.config}")
    if not paths.rules.exists():
        paths.rules.write_text(
            "# Project rules\n\nAdd rules the agents must follow. The Lead adds lessons here "
            "only after you approve them.\n",
            encoding="utf-8",
        )
    p.say("Scanning the project...")
    scan(root, cfg)
    p.say(f"Wrote {paths.understanding}")
    _code_map(p, root, cfg)
    _skills(p, root, cfg)
    _mcp(p, root, cfg)
    _test_accounts(p, root)
    _code_intelligence(p, root, cfg)
    _tickets(p, root, cfg, global_cfg)
    config.save_project(cfg, paths)
    if p.confirm("Add the Lead's instructions to AGENTS.md and CLAUDE.md?", True):
        merged = config.effective(global_cfg, cfg)
        for change in generator.sync_project(root, merged):
            p.say(f"  {change}")
    p.say("Done. Run `mobile-harness doctor` to check everything.")
    return cfg
