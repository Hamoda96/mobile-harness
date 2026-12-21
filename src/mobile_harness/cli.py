"""Command line interface: `mobile-harness`, with the short alias `mh`.

Most commands are run by the Lead agent; `setup`, `approve` and `uninstall` are for you,
in your own terminal.
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import traceback
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Any

from . import __version__, codemap, config, lsp, tickets
from .config import toml_io
from .config.schema import PROVIDERS, ROLES, deep_merge
from .core import flow
from .core.approvals import Approvals
from .core.tasks import VERIFIED_BY, Size, TaskError, TaskStore, TaskType
from .paths import ProjectPaths, find_project_root

EXIT_OK, EXIT_FAIL = 0, 1


def _text_arg(value: str | None) -> str:
    """`-` means: read the text from stdin (so quotes and newlines survive)."""
    if value in (None, "-"):
        return sys.stdin.read()
    return value


def _print(result: flow.StepResult, as_json: bool = False) -> int:
    if as_json:
        print(json.dumps(asdict(result), ensure_ascii=False, indent=2, default=str))
    else:
        print(result.message)
    return EXIT_OK if result.ok else EXIT_FAIL


# ---- task commands --------------------------------------------------------------------------


def cmd_task(args: argparse.Namespace) -> int:
    h = flow.Harness.open()
    action = args.task_action
    if action == "new":
        result = flow.start_task(
            h,
            args.title,
            _text_arg(args.request) if args.request is not None else args.title,
            TaskType(args.type),
            Size(args.size),
            on_dirty=args.on_dirty,
            pr=args.pr,
            card=args.card or "",
        )
    elif action == "step":
        steps = {
            "plan": flow.plan_step,
            "implement": flow.implement_step,
            "check": flow.check_step,
            "qa": flow.qa_step,
        }
        result = steps[args.step](h)
    elif action == "run":
        result = flow.start_background(h) if args.background else flow.run_pipeline(h)
    elif action == "status":
        result = flow.status(h, wait_s=min(float(args.wait or 0), 540.0))
    elif action == "show":
        result = _show(h, args.what)
    elif action == "answer":
        result = flow.answer(h, _text_arg(args.text))
    elif action == "approve":
        result = flow.approve_plan(h)
    elif action == "revise":
        result = flow.revise_plan(h, _text_arg(args.text))
    elif action == "report":
        result = flow.review_report(h)
    elif action == "tested":
        result = flow.tested(h, args.by)
    elif action == "waive":
        result = flow.waive(h, args.item, args.reason)
    elif action == "change":
        result = flow.request_change(h, _text_arg(args.text))
    elif action == "close":
        result = flow.close(
            h, commit_message=args.message, on_my_responsibility=args.on_my_responsibility
        )
    elif action == "push":
        result = flow.push(h, on_my_responsibility=args.on_my_responsibility)
    elif action == "retry":
        result = flow.retry(h)
    elif action == "rollback":
        result = flow.rollback(h, dry_run=args.dry_run)
    elif action == "cancel":
        result = flow.cancel(h)
    elif action == "budget":
        result = flow.add_budget(h, args.tokens)
    elif action == "model":
        result = flow.choose_model(
            h, args.role, args.model, args.reason, user_choice=args.user_choice
        )
    elif action == "include-edits":
        result = flow.include_edits(h)
    elif action == "device-test":
        if args.stop:
            result = flow.stop_device_test(h)
        else:
            note = _text_arg(args.note) if args.note is not None else ""
            result = flow.request_device_test(h, note, args.platform or "")
    elif action == "history":
        text = h.paths.history.read_text(encoding="utf-8") if h.paths.history.exists() else ""
        result = flow.StepResult(True, text.strip() or "No finished tasks yet.")
    else:  # pragma: no cover - argparse prevents this
        raise SystemExit(2)
    return _print(result, getattr(args, "json", False))


def _show(h: flow.Harness, what: str) -> flow.StepResult:
    task = h.store.require_active()
    if what == "request":
        return flow.StepResult(True, task.request)
    if what == "plan":
        data = h.load_json(task, "plan.json")
        from .core import report

        return flow.StepResult(bool(data), report.plan(task, data) if data else "No plan yet.")
    if what == "questions":
        files = sorted(h.folder(task).glob("questions-*.json"))
        if not files:
            return flow.StepResult(False, "No questions.")
        from .core import report

        data = json.loads(files[-1].read_text(encoding="utf-8"))
        return flow.StepResult(True, report.questions(task, data, h.limits.question_rounds))
    if what == "device":
        from .core import report, snapshot

        data = h.load_json(task, "device-test.json")
        if not data:
            return flow.StepResult(False, "No device test yet.")
        return flow.StepResult(True, report.device_test_text(data, snapshot.write_tree(h.root)))
    data = h.load_json(task, f"{what}.json")
    return flow.StepResult(data is not None, json.dumps(data, indent=2, ensure_ascii=False))


def _task_open(paths: ProjectPaths) -> bool:
    if paths.config.exists() and TaskStore(paths).active() is not None:
        print("A task is open. Finish or close it first, so its changes stay apart.")
        return True
    return False


def _sync_lead_rules(root: Path, cfg: dict[str, Any]) -> None:
    from .rules import generator

    agents = root / "AGENTS.md"
    if agents.exists() and generator.BEGIN in agents.read_text(encoding="utf-8"):
        generator.sync_project(root, cfg)
        print("AGENTS.md: the Lead's instructions are updated.")


def cmd_map(args: argparse.Namespace) -> int:
    root = find_project_root()
    if root is None:
        print("Run this inside your app's git repository.")
        return EXIT_FAIL
    paths = ProjectPaths(root)
    global_cfg = config.load_global()
    raw = toml_io.load(paths.config) if paths.config.exists() else {}
    cfg = config.effective(global_cfg, raw)
    action, words = args.map_action, list(args.words or [])
    if action in codemap.LOOKUPS:
        problem = codemap.lookup_problem(action, words)
        if problem:
            print(problem)
            return EXIT_FAIL
        if codemap.executable() is None or not codemap.graph_file(root).exists():
            print("This project has no code map. The Lead can turn it on: mobile-harness map on")
            return EXIT_FAIL
        here = Path.cwd().resolve()
        cwd = here if here.is_relative_to(root.resolve()) else root
        out = codemap.lookup(root, action, words, depth=args.depth, budget=args.budget, cwd=cwd)
        sys.stdout.write(out.stdout)
        if not out.ok and out.stderr.strip():
            sys.stderr.write(out.stderr)
        return EXIT_FAIL if out.timed_out else out.returncode
    if words:
        print(f"`mobile-harness map {action}` takes no names.")
        return EXIT_FAIL
    if action == "show":
        print("\n".join(codemap.describe(root, cfg)))
        return EXIT_OK
    if action == "update":
        if not codemap.enabled(cfg):
            print("The code map is off. Turn it on: mobile-harness map on")
            return EXIT_FAIL
        result = codemap.update(root)
        print(f"Code map {result.message}" if result.ok else result.message)
        return EXIT_OK if result.ok else EXIT_FAIL
    if action == "install" or (action == "on" and codemap.executable() is None):
        print(
            f"Installing Graphify {codemap.VERSION} ({codemap.LICENSE}, {codemap.URL}), "
            f"the PyPI package {codemap.PACKAGE}..."
        )
        ok, message = codemap.install()
        print(("✓ " if ok else "✗ ") + message)
        if not ok or action == "install":
            return EXIT_OK if ok else EXIT_FAIL
    if not paths.config.exists():
        print("Run `mobile-harness setup project` in the project first.")
        return EXIT_FAIL
    if _task_open(paths):
        return EXIT_FAIL
    section = dict(raw.get("map", {})) if isinstance(raw.get("map"), dict) else {}
    if action == "on":
        print("Building the code map (code only, on this computer, no AI)...")
        result = codemap.build(root)
        print(f"Code map {result.message}" if result.ok else result.message)
        if not result.ok:
            return EXIT_FAIL
        section["enabled"] = True
    else:
        section["enabled"] = False
        codemap.remove(root)
        print("The code map is off, and its files are deleted.")
    raw["map"] = section
    cfg = config.effective(global_cfg, raw)
    config.save_project(raw, paths)
    _sync_lead_rules(root, cfg)
    return EXIT_OK


def cmd_lsp(args: argparse.Namespace) -> int:
    from . import skills

    root = find_project_root()
    if root is None:
        print("Run this inside your app's git repository.")
        return EXIT_FAIL
    paths = ProjectPaths(root)
    project_cfg = config.load_project(paths) if paths.config.exists() else {}
    cfg = config.effective(config.load_global(), project_cfg)
    platforms = skills.platform_list(cfg, root)
    providers = list(cfg.get("privacy", {}).get("allowed_providers", list(PROVIDERS)))
    if args.lsp_action == "list":
        if "claude" not in providers:
            print("Language server plugins are for Claude Code, which this project does not use.")
            return EXIT_OK
        fitting = lsp.for_platforms(platforms)
        if not fitting:
            print("No language server plugin fits this project's platforms yet.")
            return EXIT_OK
        print(
            "Language server plugins for Claude Code (Anthropic's official marketplace): "
            "Claude sees the errors its edits cause right after each edit, before a build."
        )
        for ok, detail, fix in lsp.status(root, platforms, providers, every=True):
            mark = "✓" if ok else "✗" if ok is False else "-"
            print(f"{mark} {detail}" + (f"\n    {fix}" if fix else ""))
        return EXIT_OK
    names = list(dict.fromkeys(args.names or []))
    unknown = [n for n in names if n not in lsp.BY_NAME]
    if not names or unknown:
        known = ", ".join(lsp.BY_NAME)
        print(f"Not a plugin here: {', '.join(unknown)}. Known: {known}" if unknown else known)
        return EXIT_FAIL
    if _task_open(paths):
        return EXIT_FAIL
    chosen = [lsp.BY_NAME[n] for n in names]
    if args.lsp_action == "add":
        for plugin in chosen:
            if plugin.caution:
                print(f"Note: {plugin.caution}")
            if not lsp.server_found(plugin):
                print(
                    f"Note: {plugin.name} needs the `{plugin.server}` server on your PATH: "
                    f"{plugin.get_server}"
                )
        results = lsp.add(root, chosen)
    else:
        results = lsp.remove(root, chosen)
    for name, (ok, message) in results.items():
        print(f"{'✓' if ok else '✗'} {name}: {message}")
    if any(ok for ok, _ in results.values()):
        print("Claude Code sessions started from now on load the change.")
    return EXIT_OK if all(ok for ok, _ in results.values()) else EXIT_FAIL


# ---- other commands -------------------------------------------------------------------------


def cmd_setup(args: argparse.Namespace) -> int:
    from .setup.prompts import Prompter
    from .setup.wizard import setup_global, setup_project

    if not sys.stdin.isatty():
        print("Setup asks questions: run it in your own terminal.")
        return EXIT_FAIL
    prompter = Prompter()
    if args.scope == "global":
        setup_global(prompter)
    else:
        root = find_project_root()
        if root is None:
            print("Run this inside your app's git repository.")
            return EXIT_FAIL
        setup_project(prompter, root)
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace) -> int:
    from . import doctor

    lines = []
    if not args.project_only:
        print("Machine")
        lines += doctor.global_checks()
        for line in lines:
            print("  " + line.render().replace("\n", "\n  "))
    if not args.global_only:
        print("Project")
        project_lines = doctor.project_checks()
        for line in project_lines:
            print("  " + line.render().replace("\n", "\n  "))
        lines += project_lines
    failed = [line for line in lines if line.ok is False]
    print("\n" + doctor.summary(lines))
    return EXIT_FAIL if failed else EXIT_OK


def cmd_detect(args: argparse.Namespace) -> int:
    from .platforms.detect import detect

    root = find_project_root() or Path.cwd()
    result = detect(root)
    if not result.platforms:
        print("No mobile platform detected.")
        return EXIT_FAIL
    for platform in result.platforms:
        print(f"{platform}: {'; '.join(result.evidence[platform])}")
    return EXIT_OK


def cmd_scan(args: argparse.Namespace) -> int:
    from .scan import scan

    root = find_project_root()
    if root is None:
        print("Run this inside your app's git repository.")
        return EXIT_FAIL
    print(scan(root))
    return EXIT_OK


def cmd_architecture(args: argparse.Namespace) -> int:
    from . import architecture

    if args.arch_action == "list":
        for platform in architecture.PLATFORMS:
            print(f"{architecture.LABEL[platform]}:")
            for profile in architecture.for_platform(platform):
                mark = " (recommended for new projects)" if profile.recommended else ""
                print(f"  {profile.key}{mark}: {profile.name}. {profile.summary}")
        return EXIT_OK
    if args.arch_action == "profile":
        platform, _, profile_id = (args.name or "").partition("/")
        profile = architecture.get(platform, profile_id)
        if profile is None:
            print("Name a profile as <platform>/<id>. See: mobile-harness architecture list")
            return EXIT_FAIL
        print(f"# {profile.name} ({profile.key})\n\n{profile.summary}\nFits: {profile.fits}\n")
        print(profile.body.strip())
        print("\nSources (checked " + profile.checked + "):")
        print("\n".join(f"- {url}" for url in profile.sources))
        return EXIT_OK
    root = find_project_root()
    if root is None:
        print("Run this inside your app's git repository.")
        return EXIT_FAIL
    paths = ProjectPaths(root)
    project_cfg = config.load_project(paths) if paths.config.exists() else {}
    platforms = project_cfg.get("project", {}).get("platforms") or []
    if not platforms:
        from .platforms.detect import detect

        platforms = detect(root).platforms
    picks = architecture.chosen(project_cfg)
    for platform, report in architecture.analyze(root, platforms).items():
        label = architecture.LABEL[platform]
        pick = picks.get(platform)
        profile = architecture.get(platform, pick or "")
        chosen_text = (
            profile.name
            if profile
            else "the project's own pattern"
            if pick == architecture.EXISTING
            else "not chosen (run: mobile-harness setup project)"
        )
        print(f"{label}\n  New code: {chosen_text}\n  Found: {report.found()}")
        for note in report.notes:
            print(f"  - {note}")
    rules = architecture.rules_text(project_cfg, platforms)
    if rules:
        print(f"\nWhat the agents are told:\n\n{rules}")
    return EXIT_OK


def cmd_models(args: argparse.Namespace) -> int:
    from .providers import models as provider_models

    root = find_project_root()
    paths = ProjectPaths(root) if root else None
    project_cfg = config.load_project(paths) if paths and paths.config.exists() else {}
    cfg = config.effective(config.load_global(), project_cfg)
    providers = cfg.get("privacy", {}).get("allowed_providers", list(PROVIDERS))
    refresh = args.models_action == "refresh"
    if refresh:
        print("Asking each CLI which models it offers...")
    for provider in providers:
        found = provider_models.listed(provider, refresh=refresh)
        print(f"{provider}:")
        print("\n".join(provider_models.summary(cfg, provider)))
        if provider == "claude":
            print("  Offered: the aliases " + ", ".join(provider_models.CLAUDE_ALIASES))
        elif found.known:
            allow = set(provider_models.allowed(cfg, provider))
            new = [m for m in found.models if m not in allow]
            print(f"  Offered by the CLI ({found.at[:10]}): {', '.join(found.models)}")
            if refresh and new:
                print(f"  Not in the allowed list: {', '.join(new)}")
        else:
            print("  Offered by the CLI: unknown (not installed, or it could not say)")
    print(
        "\nChange the allowed list: mobile-harness config set allowed_models.<provider> "
        '\'["model-a", "model-b"]\'\n'
        "Change a default: mobile-harness config set models.<provider>.<role>.<S|M|L> <model>"
    )
    return EXIT_OK


def cmd_skills(args: argparse.Namespace) -> int:
    from . import skills
    from .rules import generator
    from .skills import install

    root = find_project_root()
    if root is None:
        print("Run this inside your app's git repository.")
        return EXIT_FAIL
    paths = ProjectPaths(root)
    project_cfg = config.load_project(paths) if paths.config.exists() else {}
    cfg = config.effective(config.load_global(), project_cfg)
    platforms = skills.platform_list(cfg, root)
    action = args.skills_action
    if action == "list":
        print("\n".join(skills.describe(root, platforms)))
        return EXIT_OK
    if action == "check":
        lines = skills.doctor_lines(root, platforms)
        for ok, detail, fix in lines:
            mark = {True: "✓", False: "✗", None: "⚠"}[ok]
            print(f"{mark} {detail}" + (f"\n    fix: {fix}" if fix and ok is not True else ""))
        if not lines:
            print("No skills installed.")
        return EXIT_FAIL if any(ok is False for ok, _, _ in lines) else EXIT_OK
    found = skills.plan(root, platforms)
    if action == "remove":
        names = args.names or []
        known = {i.name for i in found.installed}
        unknown = [n for n in names if n not in known]
        if not names or unknown:
            print(f"Not installed: {', '.join(unknown)}" if unknown else "Name the skills.")
            return EXIT_FAIL
        chosen: list[skills.Skill] = []
    elif action == "update":
        chosen = [i.skill for i in found.installed if i.update and i.skill is not None]
        if not chosen:
            print("Every catalog skill is at its reviewed version.")
            return EXIT_OK
    else:
        names = args.names or []
        if args.recommended:
            names += [s.name for s in found.missing]
        if not names:
            print("Name the skills, or use --recommended. See: mobile-harness skills list")
            return EXIT_FAIL
        unknown = [n for n in names if n not in skills.BY_NAME]
        if unknown:
            print(
                f"Not in the catalog: {', '.join(unknown)}. mobile-harness installs only "
                "reviewed skills; see: mobile-harness skills list"
            )
            return EXIT_FAIL
        chosen = [skills.BY_NAME[n] for n in dict.fromkeys(names)]
    store = TaskStore(paths) if paths.config.exists() else None
    if store is not None and store.active() is not None:
        print("A task is open. Finish or close it first, so its changes stay apart.")
        return EXIT_FAIL
    if action == "remove":
        print(f"Remove {', '.join(args.names)} from every agent CLI in this project.")
    for skill in chosen:
        print("\n".join(skills.preview(root, skill)))
        current = next((i for i in found.installed if i.name == skill.name), None)
        if action == "update" and current is not None:
            old = str(current.entry.get("commit") or "")
            print(f"  changes: {skill.source.url}/compare/{old}...{skill.source.commit}")
    if not args.yes:
        if not sys.stdin.isatty():
            print("\nNothing changed. Add --yes to go ahead.")
            return EXIT_FAIL
        if input("\nGo ahead? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Nothing changed.")
            return EXIT_OK
    if action == "remove":
        left = install.remove(root, args.names)
        print(f"Could not remove: {', '.join(left)}" if left else "Removed.")
        if paths.config.exists():
            generator.sync_project(root, cfg)
        return EXIT_FAIL if left else EXIT_OK
    problem = install.node_problem()
    if problem:
        print(f"Cannot install: {problem}.")
        return EXIT_FAIL
    providers = cfg.get("privacy", {}).get("allowed_providers", list(PROVIDERS))
    outcome = install.add(root, chosen, providers)
    for name in outcome.installed:
        notes = outcome.reviews[name].lines()
        print(f"✓ {name}: installed and checked ({notes[0]})")
        print("".join(f"    {line}\n" for line in notes[1:]), end="")
    for name, why in outcome.failed.items():
        print(f"✗ {name}: not installed, {why}")
    if not install.shared(root) and outcome.installed:
        print("The skills stay on this computer (hidden from git in .git/info/exclude).")
    if paths.config.exists():
        generator.sync_project(root, cfg)  # AGENTS.md says skills never outrank the rules
    return EXIT_OK if outcome.ok else EXIT_FAIL


def cmd_mcp(args: argparse.Namespace) -> int:
    from . import mcp, skills

    if args.mcp_action == "serve":  # started by an agent CLI: only protocol on stdout
        from .mcp import server

        return server.serve()
    if args.mcp_action == "run":  # started by an agent CLI: only protocol on stdout
        from .mcp import connections

        if len(args.names or []) != 1:
            print("mobile-harness: name one connection", file=sys.stderr)
            return EXIT_FAIL
        return connections.launch(args.names[0], config.load_global())
    root = find_project_root()
    if root is None:
        print("Run this inside your app's git repository.")
        return EXIT_FAIL
    paths = ProjectPaths(root)
    project_cfg = config.load_project(paths) if paths.config.exists() else {}
    cfg = config.effective(config.load_global(), project_cfg)
    platforms = skills.platform_list(cfg, root)
    providers = list(cfg.get("privacy", {}).get("allowed_providers", list(PROVIDERS)))
    action = args.mcp_action
    if action == "list":
        print("\n".join(mcp.describe(root, platforms, providers)))
        return EXIT_OK
    if action == "check":
        lines = mcp.doctor_lines(root, platforms, providers)
        for ok, detail, fix in lines:
            mark = {True: "✓", False: "✗", None: "⚠"}[ok]
            print(f"{mark} {detail}" + (f"\n    fix: {fix}" if fix and ok is not True else ""))
        if not lines:
            print("No MCP servers added by mobile-harness.")
        return EXIT_FAIL if any(ok is False for ok, _, _ in lines) else EXIT_OK
    names = list(dict.fromkeys(args.names or []))
    adding: list[mcp.Server] = []
    removing: list[str] = []
    if action == "remove":
        ours = {n for entries in mcp.managed(root).values() for n in entries}
        unknown = [n for n in names if n not in ours]
        if not names or unknown:
            print(
                f"Not added by mobile-harness: {', '.join(unknown)}"
                if unknown
                else "Name the servers. See: mobile-harness mcp list"
            )
            return EXIT_FAIL
        removing = names
    else:
        if args.recommended:
            names += [s.name for s in mcp.recommended(root, platforms, providers)]
            if not names:
                print("Nothing to add: the recommended servers are there or cannot run here.")
                return EXIT_OK
        if not names:
            print("Name the servers, or use --recommended. See: mobile-harness mcp list")
            return EXIT_FAIL
        own = mcp.user_connections()
        unknown = [n for n in names if mcp.lookup(n, None) is None]
        if unknown:
            print(
                f"Not in the catalog or your connections: {', '.join(unknown)}. "
                "See: mobile-harness mcp list"
            )
            return EXIT_FAIL
        for name in dict.fromkeys(names):
            server = mcp.find(name) or (own[name].server() if name in own else None)
            assert server is not None
            problems = mcp.missing_needs(server)
            if problems:
                print(f"{server.name}: not added, {'; '.join(problems)}.")
                continue
            adding.append(server)
        if not adding:
            return EXIT_FAIL
    store = TaskStore(paths) if paths.config.exists() else None
    if store is not None and store.active() is not None:
        print("A task is open. Finish or close it first, so its changes stay apart.")
        return EXIT_FAIL
    try:
        changes = mcp.plan(root, adding, removing, providers)
    except mcp.McpError as exc:
        print(f"Nothing changed: {exc}")
        return EXIT_FAIL
    for server in adding:
        print("\n".join(mcp.preview(server)))
    for change in changes:
        for name in change.skipped:
            print(f"{change.rel}: left alone, you defined {name} yourself")
    if not any(c.added or c.removed for c in changes):
        print("Nothing to change.")
        return EXIT_OK
    for change in changes:
        print(f"\n{change.diff()}", end="")
        if change.tracked:
            print(f"Note: {change.rel} is in git, so your team gets this change when you commit.")
    if not args.yes:
        if not sys.stdin.isatty():
            print("\nNothing changed. Add --yes to go ahead.")
            return EXIT_FAIL
        if input("\nGo ahead? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Nothing changed.")
            return EXIT_OK
    backup = mcp.apply(root, changes)
    if paths.config.exists():
        from .rules import generator

        generator.sync_project(root, cfg)  # AGENTS.md names the servers and the device rule
    for change in changes:
        done = [f"added {n}" for n in change.added] + [f"removed {n}" for n in change.removed]
        if done:
            print(f"✓ {change.rel}: {', '.join(done)}")
    if backup is not None:
        print(f"Backup of the old files: {backup.relative_to(root).as_posix()}")
    if adding:
        print("Start a new agent session to load them.")
        for server in adding:
            if hint := mcp.sign_in_hint(server):
                print(hint)
        if (
            any(c.cli == "codex" and c.added for c in changes)
            and mcp.codex_trusted(root) is not True
        ):
            print("Codex loads them only after you trust this project (open codex here once).")
    return EXIT_OK


def _account_lines(cfg: dict[str, Any], current: str) -> list[str]:
    from . import accounts

    found = accounts.load(cfg)
    if not found:
        return [
            "No accounts yet. Add one:",
            "  mobile-harness account add <id> --login <github user> --name <name> "
            "--email <commit email> [--ssh-key ~/.ssh/<key>]",
        ]
    lines = ["Accounts:"]
    for account in found.values():
        mark = "*" if account.id == current else " "
        key = f", key {account.ssh_key}" if account.ssh_key else ""
        here = "   <- this project" if account.id == current else ""
        lines.append(
            f" {mark} {account.id}: {account.login} on {account.host}, {account.email}{key}{here}"
        )
    return lines


def cmd_account(args: argparse.Namespace) -> int:
    """GitHub accounts: defined once on this computer, each project picks one."""
    from . import accounts

    root = find_project_root()
    paths = ProjectPaths(root) if root else None
    global_cfg = config.load_global()
    project_raw = toml_io.load(paths.config) if paths is not None and paths.config.exists() else {}
    cfg = config.effective(global_cfg, project_raw)
    current = accounts.chosen_id(root, cfg) if root is not None else ""
    found = accounts.load(global_cfg)
    action = args.account_action

    if action == "list":
        print("\n".join(_account_lines(global_cfg, current)))
        hosts = sorted({a.host for a in found.values()} | {"github.com"})
        for host in hosts:
            logins = accounts.gh_logins(host)
            if logins:
                active = accounts.gh_active_login(host)
                named = [f"{login} (active)" if login == active else login for login in logins]
                print(f"gh is signed in on {host} as: {', '.join(named)}")
                known = {a.login for a in found.values() if a.host == host}
                extra = [login for login in logins if login not in known]
                if extra:
                    print(f"  Not added yet: {', '.join(extra)}")
        if root is not None and not current:
            print("This project uses the computer's own git name and email.")
        return EXIT_OK

    if action == "check":
        if root is None:
            print("Run this inside your app's git repository.")
            return EXIT_FAIL
        lines = accounts.doctor_lines(root, cfg)
        if not lines:
            print("This project uses the computer's own git name and email.")
            return EXIT_OK
        for ok, detail, fix in lines:
            mark = {True: "✓", False: "✗", None: "⚠"}[ok]
            print(f"{mark} {detail}" + (f"\n    fix: {fix}" if fix and ok is not True else ""))
        return EXIT_FAIL if any(ok is False for ok, _, _ in lines) else EXIT_OK

    if not args.id:
        print(f"Name the account: mobile-harness account {action} <id>")
        return EXIT_FAIL

    if action == "add":
        if not (args.login and args.name and args.email):
            print("Give --login (the GitHub user), --name and --email (for commits).")
            return EXIT_FAIL
        account = accounts.Account(
            args.id, args.login, args.name, args.email, args.host, args.ssh_key or ""
        )
        updated = deep_merge(global_cfg, {})
        updated.setdefault("accounts", {})[account.id] = account.to_cfg()
        problems = [p for p in accounts.problems(updated) if p.startswith("accounts.")]
        if problems:
            print("Not saved:\n- " + "\n- ".join(problems))
            return EXIT_FAIL
        key = account.key_path
        if key is not None and not key.is_file():
            print(f"Not saved: {args.ssh_key} is not a file. Give the private key, not the .pub.")
            return EXIT_FAIL
        config.save_global(updated)
        print(f"{'Updated' if args.id in found else 'Added'} {account.label()}")
        if account.login not in accounts.gh_logins(account.host):
            print(
                f"gh is not signed in as {account.login} yet. For HTTPS remotes, run: "
                f"gh auth login --hostname {account.host}"
            )
        print(f"Use it in a project: mobile-harness account use {account.id}")
        return EXIT_OK

    if action == "remove":
        if args.id not in found:
            print(f"No account {args.id}. See: mobile-harness account list")
            return EXIT_FAIL
        if args.id == current:
            print("This project uses it. Run `mobile-harness account use none` first.")
            return EXIT_FAIL
        updated = deep_merge(global_cfg, {})
        updated["accounts"].pop(args.id)
        if updated.get("git", {}).get("account") == args.id:
            updated["git"]["account"] = ""
        config.save_global(updated)
        print(f"Removed {args.id}. Projects that used it keep their git settings until you run")
        print("`mobile-harness account use none` or pick another account there.")
        return EXIT_OK

    # use
    if root is None or paths is None:
        print("Run this inside your app's git repository.")
        return EXIT_FAIL
    chosen_account: accounts.Account | None = None
    if args.id != "none":
        chosen_account = found.get(args.id)
        if chosen_account is None:
            print(f"No account {args.id}.")
            print("\n".join(_account_lines(global_cfg, current)))
            return EXIT_FAIL
    if paths.config.exists():
        store = TaskStore(paths)
        if store.active() is not None:
            print("A task is open. Finish or close it first, so its commits keep one identity.")
            return EXIT_FAIL
    chosen = accounts.plan(root, chosen_account)
    for note in chosen.notes:
        print(f"Note: {note}")
    for key in chosen.kept:
        print(f"{key}: left alone, you changed it yourself")
    if chosen.changes:
        print("This repository's git config (.git/config) changes:")
        print("\n".join(chosen.lines()))
        if not args.yes:
            if not sys.stdin.isatty():
                print("\nNothing changed. Add --yes to go ahead.")
                return EXIT_FAIL
            if input("\nGo ahead? [y/N] ").strip().lower() not in ("y", "yes"):
                print("Nothing changed.")
                return EXIT_OK
    else:
        print("Nothing to change in the git config.")
    backup = accounts.apply(root, chosen)
    if paths.config.exists():
        raw = toml_io.load(paths.config)
        raw.setdefault("git", {})["account"] = chosen_account.id if chosen_account else ""
        config.save_project(raw, paths)
    if chosen_account is None:
        print("✓ This project uses the computer's own git name and email again.")
    else:
        print(f"✓ This project commits as {chosen_account.name} <{chosen_account.email}>.")
        where = accounts.remote(root)
        if (
            where is not None
            and not where.ssh
            and where.host == chosen_account.host
            and chosen_account.login not in accounts.gh_logins(chosen_account.host)
        ):
            print(
                f"Pushing over HTTPS needs gh signed in as {chosen_account.login}: "
                f"gh auth login --hostname {chosen_account.host}"
            )
    if backup is not None:
        print(f"Backup of the old git config: {backup.relative_to(root).as_posix()}")
    return EXIT_OK


def cmd_profiles(args: argparse.Namespace) -> int:
    """Agent CLI accounts & profiles: saved globally, picked per project."""
    from .providers import profiles as provider_profiles
    from .rules import generator

    global_cfg = config.load_global()
    root = find_project_root()
    paths = ProjectPaths(root) if root else None
    project_cfg = config.load_project(paths) if paths and paths.config.exists() else {}
    effective_cfg = config.effective(global_cfg, project_cfg)
    allowed = effective_cfg.get("privacy", {}).get("allowed_providers", list(PROVIDERS))
    action = args.profiles_action

    if action == "list":
        all_saved = provider_profiles.load_all(global_cfg)
        for provider in PROVIDERS:
            if provider not in allowed and not all_saved.get(provider):
                continue
            global_def = provider_profiles.selected_id(global_cfg, provider)
            project_sel = (
                str((project_cfg.get("providers") or {}).get(provider, "") or "")
                if root is not None
                else ""
            )
            eff_sel = provider_profiles.selected_id(effective_cfg, provider)
            print(f"{provider}:")
            profs = all_saved.get(provider, {})
            if not profs:
                status = provider_profiles.auth_status(provider)
                print(f"  (no profiles saved; CLI default: {status.summary()})")
                continue
            for pid, prof in profs.items():
                tags = []
                if pid == global_def:
                    tags.append("global default")
                if root is not None and pid == project_sel:
                    tags.append("this project")
                elif root is not None and pid == eff_sel and not project_sel:
                    tags.append("active via default")
                tag_str = f" [{', '.join(tags)}]" if tags else ""
                print(f"  - {prof.label()}{tag_str}")
        print(
            "\nAdd a global profile: mobile-harness profiles add <claude|codex|agy> <id> "
            "[--dir <path>] [--email <email>]"
        )
        print("Pick for this project: mobile-harness profiles use <provider> <id|default|none>")
        return EXIT_OK

    if action == "check":
        failed = False
        for provider in allowed:
            for ok, detail, fix in provider_profiles.global_lines(global_cfg, provider):
                mark = {True: "✓", False: "✗", None: "⚠"}[ok]
                print(f"{mark} {detail}" + (f"\n    fix: {fix}" if fix and ok is not True else ""))
                if ok is False:
                    failed = True
        if root is not None:
            for ok, detail, fix in provider_profiles.project_lines(effective_cfg):
                mark = {True: "✓", False: "✗", None: "⚠"}[ok]
                print(
                    f"{mark} [project] {detail}"
                    + (f"\n    fix: {fix}" if fix and ok is not True else "")
                )
                if ok is False:
                    failed = True
        return EXIT_FAIL if failed else EXIT_OK

    provider = args.provider
    pid = args.id
    if provider not in PROVIDERS or not pid:
        print(f"Usage: mobile-harness profiles {action} <claude|codex|agy> <id>")
        return EXIT_FAIL

    if action == "add":
        dir_val = (args.dir or "").strip()
        email_val = (args.email or "").strip()
        status = provider_profiles.auth_status(provider, dir_val)
        if not email_val and status.email:
            email_val = status.email
        prof = provider_profiles.Profile(provider, pid, dir_val, email_val)
        updated = deep_merge(global_cfg, {})
        updated.setdefault("provider_profiles", {}).setdefault(provider, {})[pid] = prof.to_cfg()
        if args.default:
            updated.setdefault("providers", {})[provider] = pid
        problems = [
            msg
            for msg in provider_profiles.problems(updated)
            if msg.startswith((f"provider_profiles.{provider}.{pid}", f"providers.{provider}"))
        ]
        if problems:
            print("Not saved:\n- " + "\n- ".join(problems))
            return EXIT_FAIL
        config.save_global(updated)
        existed = pid in provider_profiles.for_provider(global_cfg, provider)
        print(f"{'Updated' if existed else 'Added'} {provider} profile {prof.label()}")
        if prof.supports_dir and prof.dir_path is not None and generator.hook_installed(provider):
            hook_path = generator.install_hook(provider, config_dir=prof.dir_path)
            print(f"  guard installed in {hook_path}")
        if status.logged_in is False:
            print(f"Not signed in yet. Run: {provider_profiles.login_hint(provider, prof.dir)}")
        elif (
            status.logged_in is True
            and prof.email
            and status.email
            and prof.email.lower() != status.email.lower()
        ):
            print(
                f"Note: {provider} is currently signed in as {status.email}, while this profile "
                f"expects {prof.email}. Run: "
                f"{provider_profiles.login_hint(provider, prof.dir, switch=True)}"
            )
        print(f"Use it in a project: mobile-harness profiles use {provider} {pid}")
        return EXIT_OK

    if action == "remove":
        saved = provider_profiles.for_provider(global_cfg, provider)
        if pid not in saved:
            print(f"No {provider} profile named {pid}. See: mobile-harness profiles list")
            return EXIT_FAIL
        updated = deep_merge(global_cfg, {})
        updated.setdefault("provider_profiles", {}).setdefault(provider, {}).pop(pid, None)
        if updated.get("providers", {}).get(provider) == pid:
            updated["providers"][provider] = ""
        config.save_global(updated)
        print(f"Removed {provider} profile {pid}.")
        return EXIT_OK

    # use
    from .providers import manage

    scope = args.scope or ("project" if root is not None else "global")
    ok = manage.apply_use(provider, pid, root=root, scope=scope)
    return EXIT_OK if ok else EXIT_FAIL


def cmd_provider_shortcut(args: argparse.Namespace) -> int:
    """Quick interactive account viewer/switcher: `harness claude|codex|agy [profile]`."""
    from .providers import manage
    from .setup.prompts import Prompter

    provider = args.provider_name
    root = find_project_root()
    if args.profile:
        scope = "global" if args.global_scope else ("project" if root is not None else "global")
        ok = manage.apply_use(provider, args.profile, root=root, scope=scope)
        return EXIT_OK if ok else EXIT_FAIL
    if not sys.stdin.isatty():
        print("\n".join(manage.status_lines(provider, root)))
        return EXIT_OK
    return manage.manage_provider(provider, Prompter(), root)


def cmd_connect(args: argparse.Namespace) -> int:
    """Unified hub and switcher for `harness connect` and `harness <service>`."""
    from .mcp import connect
    from .providers import manage as provider_manage
    from .setup.prompts import Prompter

    root = find_project_root()
    service = (args.service or "").strip()
    target = (args.target or "").strip()

    if not service:
        if not sys.stdin.isatty():
            print("\n".join(connect.overview_lines(root)))
            return EXIT_OK
        return connect.manage_connect(Prompter(), root)

    resolved = connect.resolve_service(service, root=root)
    if resolved is None:
        print(f"No connection or service named '{service}'. See: harness connect")
        return EXIT_FAIL

    kind, name = resolved
    if kind == "provider":
        if target:
            scope = "global" if args.global_scope else ("project" if root is not None else "global")
            ok = provider_manage.apply_use(name, target, root=root, scope=scope)
            return EXIT_OK if ok else EXIT_FAIL
        if not sys.stdin.isatty():
            print("\n".join(provider_manage.status_lines(name, root)))
            return EXIT_OK
        return provider_manage.manage_provider(name, Prompter(), root)

    if kind == "github":
        if target:
            ok = connect.apply_github_switch(target, root=root)
            return EXIT_OK if ok else EXIT_FAIL
        if not sys.stdin.isatty():
            print("\n".join(connect.github_status_lines(root)))
            return EXIT_OK
        return connect.manage_github(Prompter(), root)

    if target:
        ok = connect.apply_service_switch(name, target, root=root)
        return EXIT_OK if ok else EXIT_FAIL
    if not sys.stdin.isatty():
        print("\n".join(connect.service_status_lines(name, root)))
        return EXIT_OK
    return connect.manage_service(name, Prompter(), root)


def cmd_providers(args: argparse.Namespace) -> int:
    """Show provider auth/cooldown status, or clear stale cooldowns."""
    from . import doctor
    from .providers import REGISTRY
    from .providers import profiles as provider_profiles
    from .providers.fallback import Health

    health = Health()
    if args.providers_action == "reset":
        target = args.provider or None
        profile = (args.profile or "").strip()
        if target and target not in PROVIDERS:
            print(f"Unknown provider: {target}. Use one of: {', '.join(PROVIDERS)}")
            return EXIT_FAIL
        cleared = health.clear(target, profile=profile)
        who = f"{target} ({profile})" if target and profile else (target or "all providers")
        print(
            f"Cleared {cleared} cooldown(s) for {who}."
            if cleared
            else f"No active cooldown for {who}."
        )
        return EXIT_OK

    global_cfg = config.load_global()
    root = find_project_root()
    paths = ProjectPaths(root) if root else None
    project_cfg = config.load_project(paths) if paths and paths.config.exists() else {}
    cfg = config.effective(global_cfg, project_cfg)
    allowed = cfg.get("privacy", {}).get("allowed_providers", list(PROVIDERS))
    targets = [args.provider] if args.provider else allowed
    for name in targets:
        if name not in REGISTRY:
            print(f"Unknown provider: {name}. Use one of: {', '.join(PROVIDERS)}")
            return EXIT_FAIL
        provider = REGISTRY[name]
        version = provider.version()
        if version is None:
            print(f"⚠ {name}: not installed")
            continue
        prof = provider_profiles.selected(cfg, name)
        prof_note = f" [profile: {prof.label()}]" if prof else ""
        print(f"✓ {name}: {version}{prof_note}")
        status = provider_profiles.auth_status(
            name, prof.dir if prof else "", exe=provider.executable()
        )
        mark = {True: "✓", False: "✗", None: "⚠"}[status.logged_in]
        print(f"  {mark} auth: {status.summary()}")
        if status.logged_in is False:
            print(f"      fix: {provider_profiles.login_hint(name, prof.dir if prof else '')}")
        for line in doctor.cooldown_lines(health, name):
            print("  " + line.render().replace("\n", "\n  "))
    return EXIT_OK


def cmd_git_credential(args: argparse.Namespace) -> int:
    """git's credential helper for a project's account: gh gives the token, nothing is kept.

    git runs it; agents never do (the guard denies it). It answers only `get`, only for its
    own host and login, and prints nothing else to stdout.
    """
    from . import accounts

    if args.operation != "get":
        return EXIT_OK  # store and erase: gh owns the token, so there is nothing to do
    request: dict[str, str] = {}
    for line in sys.stdin:
        line = line.rstrip("\r\n")
        if not line:
            break
        key, _, value = line.partition("=")
        request[key] = value
    if request.get("protocol", "https") != "https":
        return EXIT_OK
    if request.get("host", "").lower() != args.host.lower():
        return EXIT_OK
    if request.get("username") and request["username"] != args.login:
        return EXIT_OK
    account = accounts.Account("", args.login, "", "", args.host)
    token = accounts.gh_token(account)
    if token is None:
        print(
            f"mobile-harness: gh has no token for {args.login} on {args.host}. "
            f"Run: gh auth login --hostname {args.host}",
            file=sys.stderr,
        )
        return EXIT_OK
    sys.stdout.write(f"username={args.login}\npassword={token}\n")
    sys.stdout.flush()
    return EXIT_OK


def _hidden(prompt: str) -> str:
    import getpass

    return getpass.getpass(prompt).strip()


def cmd_test_accounts(args: argparse.Namespace) -> int:
    from . import credstore, mcp, testaccounts

    root = find_project_root()
    paths = ProjectPaths(root) if root else None
    if root is None or paths is None or not paths.config.exists():
        print("Run `mobile-harness setup project` in the project first.")
        return EXIT_FAIL
    action = args.ta_action
    names = list(dict.fromkeys(args.names or []))
    if action == "list":
        print("\n".join(testaccounts.describe(root)))
        return EXIT_OK
    if action == "remove":
        unknown = [n for n in names if testaccounts.find(root, n) is None]
        if not names or unknown:
            print(
                f"No test account named: {', '.join(unknown)}"
                if unknown
                else "Name the test accounts. See: mobile-harness test-accounts"
            )
            return EXIT_FAIL
        for name in names:
            testaccounts.remove(root, name)
            print(f"✓ Removed {name}, and its password from {credstore.describe()}.")
        return EXIT_OK
    if len(names) != 1:
        print("Name one test account: mobile-harness test-accounts add qa")
        return EXIT_FAIL
    name = names[0]
    if not sys.stdin.isatty():
        print("Add test accounts in your own terminal: the password is typed there.")
        return EXIT_FAIL
    if not credstore.backend():
        print("This computer has no credential store mobile-harness can use for the password.")
        return EXIT_FAIL
    old = testaccounts.find(root, name)
    print("Use an account on a test server, never a real person's account.")
    username = args.username
    if username is None:
        default = old.username if old else ""
        username = input(f"User name{f' [{default}]' if default else ''}: ").strip() or default
    note = args.note
    if note is None:
        default = old.note if old else ""
        hint = f" [{default}]" if default else " (optional, e.g. a premium user on staging)"
        note = input(f"What is it for?{hint}: ").strip() or default
    keep = old is not None and testaccounts.has_password(root, name)
    secret = _hidden(f"Password{' (Enter keeps the saved one)' if keep else ''}: ")
    if not secret and not keep:
        print("Nothing saved: the password is empty.")
        return EXIT_FAIL
    try:
        testaccounts.save(root, testaccounts.TestAccount(name, username, note), secret or None)
    except (testaccounts.AccountError, credstore.StoreError) as exc:
        print(f"Not saved: {exc}")
        return EXIT_FAIL
    print(f"✓ Saved {name} ({username.strip()}); its password is in {credstore.describe()}.")
    if not mcp.device_test_clis(root):
        print("For agent device tests, add agent-device: mobile-harness mcp add agent-device")
        return EXIT_OK
    return _add_harness_server(root, args.yes)


def _add_harness_server(root: Path, yes: bool) -> int:
    """The tester types logins through the harness's own MCP server: add it where needed."""
    from . import mcp

    try:
        changes = mcp.harness_server_changes(root)
    except mcp.McpError as exc:
        print(f"The tester cannot log in yet: {exc}")
        return EXIT_FAIL
    if not changes:
        return EXIT_OK
    files = ", ".join(c.rel for c in changes)
    print(
        "The tester logs in through mobile-harness's own MCP server (no download): its tool "
        f"types the password, so no agent sees it. It goes in {files}."
    )
    if not yes and input("Add it? [Y/n] ").strip().lower() in ("n", "no"):
        print("Later: mobile-harness mcp add mobile-harness")
        return EXIT_OK
    mcp.apply(root, changes)
    for change in changes:
        print(f"✓ {change.rel}: added {', '.join(change.added)}")
    print("Start a new agent session to load it.")
    return EXIT_OK


def cmd_flows(args: argparse.Namespace) -> int:
    """Maestro flows: the project's regression suite, and the ones a tester proposed."""
    from .platforms import maestro

    h = flow.Harness.open()
    action = args.flows_action
    task, proposed = flow.proposed_flows(h)
    if action == "list":
        saved = maestro.suite(h.root)
        print(f"Regression flows in {maestro.FOLDER}/: {', '.join(saved) or 'none'}")
        if proposed:
            names = ", ".join(p.name for p in proposed)
            print(f"Proposed by the tester (task {task.id if task else '?'}): {names}")
            print("Keep them: mobile-harness flows keep")
        if maestro.find() is None:
            print(maestro.INSTALL)
        return EXIT_OK
    if action == "keep":
        if task is None or not proposed:
            print("No proposed flows: an agent device test writes them.")
            return EXIT_FAIL
        added = maestro.keep_flows(h.root, proposed, task.id)
        for path in added:
            print(f"✓ Added {path}")
        skipped = len(proposed) - len(added)
        if skipped:
            print(f"{skipped} flow(s) were already there and were left as they are.")
        if added:
            print(
                "They are new files in your change, not reviewed by QA. Read them, and run "
                "them on a device: mobile-harness flows run"
            )
        return EXIT_OK
    result = flow.run_regression(h, args.platform or "")
    print(result.message)
    return EXIT_OK if result.ok else EXIT_FAIL


def cmd_metrics(args: argparse.Namespace) -> int:
    """What finished tasks cost, and how often the work came back."""
    from .core import metrics

    h = flow.Harness.open()
    items = metrics.load(h.paths.metrics)
    if args.last:
        items = items[-args.last :]
    if args.json:
        print(json.dumps({"tasks": items, "summary": metrics.summary(items)}, indent=2))
    else:
        print(metrics.text(items))
    return EXIT_OK


def cmd_scenarios(args: argparse.Namespace) -> int:
    """Each task told as a story: what you asked, what the team did, and how it ended."""
    from .core import scenario

    h = flow.Harness.open()
    if args.task:
        wanted = args.task
        saved = scenario.scenarios_dir(h.paths.dir)
        match = sorted(saved.glob(f"{wanted}*.md")) if saved.is_dir() else []
        active = h.store.active()
        if active is not None and active.id.startswith(wanted):
            print(scenario.render(active, h.folder(active), h.ledger.runs(active.id)), end="")
            return EXIT_OK
        if len(match) == 1:
            print(match[0].read_text(encoding="utf-8"), end="")
            return EXIT_OK
        print(
            f"More than one task starts with {wanted}: " + ", ".join(p.stem for p in match)
            if match
            else f"No scenario for {wanted}. `mobile-harness scenarios` lists them."
        )
        return EXIT_FAIL
    ended = scenario.listed(h.paths.dir)
    if args.last:
        ended = ended[: args.last]
    if args.json:
        print(json.dumps(ended, indent=2, ensure_ascii=False))
        return EXIT_OK
    active = h.store.active()
    if active is not None:
        print(f"{active.id}  in progress ({active.state})")
    for item in ended:
        why = f": {item['why']}" if item.get("why") else ""
        print(
            f"{item['task']}  {str(item.get('at', ''))[:10]}  {item.get('type')} "
            f"{item.get('size')}  {item.get('outcome')}{why}  ({item.get('tokens', 0):,} tokens)"
        )
    if active is None and not ended:
        print("No tasks yet.")
    else:
        print("\nShow one: mobile-harness scenarios <task>")
    return EXIT_OK


def cmd_problems(args: argparse.Namespace) -> int:
    """Problems across tasks: what failed, whose work came back, where the fix belongs."""
    from .core import scenario

    h = flow.Harness.open()
    items = scenario.load_problems(h.paths.dir)
    if args.json:
        print(json.dumps({"summary": scenario.summary(items), "problems": items}, indent=2))
    else:
        print(scenario.summary_text(items, recent=args.last or 15), end="")
    return EXIT_OK


def cmd_lessons(args: argparse.Namespace) -> int:
    """Problems that keep coming back, as rules for the agents; and the saved ones."""
    h = flow.Harness.open()
    if args.lessons_action == "add":
        return _print(flow.add_lesson(h, args.key))
    if args.lessons_action == "keep":
        return _print(flow.keep_lesson(h, args.key))
    print(flow.lessons_report(h))
    return EXIT_OK


def cmd_eval(args: argparse.Namespace) -> int:
    """Golden tasks on small fixture apps: the checks' catch rate, and the team's numbers."""
    from datetime import datetime

    from .evals import gates, runner, spec
    from .evals import report as eval_report
    from .setup.prompts import Prompter

    try:
        root = spec.find_root(Path.cwd(), args.dir)
        if args.eval_action == "report":
            sources = [Path(p) for p in args.files] or [root / "results"]
            print(eval_report.markdown(eval_report.load(sources)))
            return EXIT_OK
        tasks = spec.load_all(root, args.task or None)
    except spec.SpecError as exc:
        print(str(exc))
        return EXIT_FAIL
    if args.eval_action == "list":
        for task in tasks:
            parts = [f"{len(task.verify)} checks"] if task.verify else []
            if task.defects:
                parts.append(f"{len(task.defects)} known bad changes")
            print(f"{task.id} ({task.platform}, {task.type} {task.size}): {task.title}")
            print(f"  {', '.join(parts)}")
        print("Variants: " + ", ".join(f"{v.name} ({v.about})" for v in runner.VARIANTS.values()))
        return EXIT_OK
    if args.eval_action == "gates":
        results = gates.run(tasks, keep=args.keep)
        print()
        print(gates.summary(results))
        if args.json:
            print(json.dumps([r.to_dict() for r in results], indent=2))
        bad = any(r.outcome in (gates.MISSED, gates.FAILED) for r in results)
        return EXIT_FAIL if bad else EXIT_OK
    names = [n.strip() for n in args.variant.split(",") if n.strip()]
    unknown = [n for n in names if n not in runner.VARIANTS]
    if unknown:
        print(f"Unknown variant: {', '.join(unknown)}. Known: {', '.join(runner.VARIANTS)}")
        return EXIT_FAIL
    variants = [runner.VARIANTS[n] for n in names]
    global_cfg = config.load_global()
    provider = args.provider or global_cfg.get("lead", {}).get("provider", "claude")
    judged = [t for t in tasks if t.verify]
    runs = len(judged) * len(variants) * args.repeat
    print(
        f"{runs} runs: {len(judged)} tasks x {len(variants)} variants x {args.repeat}. "
        "Each one runs the real agents and spends tokens on your accounts "
        f"(single-provider variants use {provider})."
    )
    if not args.yes and not Prompter().confirm("Start?", False):
        print("Stopped. Nothing ran.")
        return EXIT_OK
    out = Path(args.out) if args.out else root / "results"
    out_file = out / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}.jsonl"
    results = runner.run(
        judged,
        variants,
        provider=provider,
        repeat=args.repeat,
        out_file=out_file,
        setup=args.setup,
        keep=args.keep,
    )
    print()
    print(eval_report.markdown(results))
    print(f"\nSaved {out_file}")
    return EXIT_OK


def cmd_connections(args: argparse.Namespace) -> int:
    """Your own MCP servers: imported from the agent CLIs, secrets in the credential store."""
    import shlex

    from . import credstore, mcp
    from .mcp import connections as conns

    global_cfg = config.load_global()
    have = conns.load(global_cfg)
    root = find_project_root()
    action = args.connections_action
    names = list(dict.fromkeys(args.names or []))

    if action == "list":
        if not have:
            print("No connections yet. Bring in the servers you already use:")
            print("  mobile-harness connections import")
            return EXIT_OK
        ours = mcp.managed(root) if root else {}
        for conn in have.values():
            print(f"{conn.name}: {conn.shown()}")
            if conn.secrets:
                missing = conns.missing_secrets(conn)
                count = f"{len(conn.secrets) - len(missing)} of {len(conn.secrets)}"
                gone = f" (missing: {', '.join(missing)})" if missing else ""
                print(f"    secrets in {credstore.describe()}: {count}{gone}")
            if root is not None:
                used = [cli for cli, entries in ours.items() if conn.name in entries]
                print(f"    {'used here by ' + ', '.join(used) if used else 'not used here'}")
        print("Add one to a project: mobile-harness mcp add <name>")
        return EXIT_OK

    if action == "check":
        from .guard import mcp_rules
        from .mcp import client

        chosen = [have[n] for n in names if n in have] if names else list(have.values())
        unknown = [n for n in names if n not in have]
        if unknown:
            print(f"No connection named {', '.join(unknown)}.")
            return EXIT_FAIL
        failed = False
        for conn in chosen:
            missing = conns.missing_secrets(conn)
            if missing:
                failed = True
                print(f"✗ {conn.name}: missing secrets: {', '.join(missing)}")
                print(f"    fix: mobile-harness connections secret {missing[0]}")
                continue
            if conn.needs_launcher:
                argv = [sys.executable, "-m", "mobile_harness", "mcp", "run", conn.name]
                env = None
            elif conn.transport == "stdio":
                import os

                argv, env = [conn.command, *conn.args], {**os.environ, **dict(conn.env)}
            else:
                print(
                    f"⚠ {conn.name}: signs in through each CLI (Claude Code and Antigravity: "
                    f"/mcp; Codex: codex mcp login {conn.name})"
                )
                continue
            result = client.probe(argv, env=env)
            if not result.ok:
                failed = True
                print(f"✗ {conn.name}: {result.problem}")
                continue
            tools = [mcp_rules.parse(f"mcp__{conn.name}__{t}", [conn.name]) for t in result.tools]
            reads = sum(1 for t in tools if t.read)
            print(
                f"✓ {conn.name}: {result.server or 'the server'} answers with "
                f"{len(tools)} tools ({reads} only read; the rest ask you first)"
            )
        return EXIT_FAIL if failed else EXIT_OK

    if action == "secret":
        known = {s for conn in have.values() for s in conn.secrets}
        if len(names) != 1 or names[0] not in known:
            print("Name one secret: " + (", ".join(sorted(known)) or "no connection uses one"))
            return EXIT_FAIL
        if not sys.stdin.isatty():
            print("Type secrets in your own terminal.")
            return EXIT_FAIL
        value = _hidden(f"New value for {names[0]} (hidden): ")
        if not value:
            print("Nothing changed.")
            return EXIT_OK
        try:
            credstore.put(names[0], value)
        except credstore.StoreError as exc:
            print(f"Not saved: {exc}")
            return EXIT_FAIL
        print(f"✓ Saved {names[0]} in {credstore.describe()}.")
        return EXIT_OK

    if action == "remove":
        if not names or any(n not in have for n in names):
            print("Name your connections. See: mobile-harness connections list")
            return EXIT_FAIL
        ours = mcp.managed(root) if root else {}
        used = [n for n in names if any(n in entries for entries in ours.values())]
        if used:
            print(
                f"This project uses {', '.join(used)}. First: mobile-harness mcp remove {used[0]}"
            )
            return EXIT_FAIL
        updated = deep_merge(global_cfg, {})
        for name in names:
            updated["connections"].pop(name, None)
            gone = conns.forget_secrets(have[name])
            print(f"✓ Removed {name}" + (f" and {len(gone)} secret(s)" if gone else ""))
        config.save_global(updated)
        print("Other projects that use them show it in `mobile-harness doctor`.")
        return EXIT_OK

    if action == "add":
        if len(names) != 1:
            print(
                "Name the connection: mobile-harness connections add <name> --url ... | --run ..."
            )
            return EXIT_FAIL
        name = names[0]
        if name in have or mcp.find(name) is not None:
            print(f"{name} is taken (a connection or a catalog server).")
            return EXIT_FAIL
        if bool(args.url) == bool(args.run):
            print(
                "Give either --url (a remote server; '-' to type it hidden) or --run '<command>'."
            )
            return EXIT_FAIL
        interactive = sys.stdin.isatty()
        asked = [h for h in args.header or [] if ":" not in h] + list(args.secret_env or [])
        if (args.url == "-" or asked) and not interactive:
            print("Type secrets in your own terminal.")
            return EXIT_FAIL
        forced: set[str] = set()
        headers: dict[str, str] = {}
        for item in args.header or []:
            key, sep, value = item.partition(":")
            if not sep:
                value, forced = (
                    _hidden(f"{key.strip()} header value (hidden): "),
                    forced | {f"header/{key.strip()}"},
                )
            headers[key.strip()] = value.strip()
        env: dict[str, str] = {}
        for item in args.env or []:
            key, sep, value = item.partition("=")
            if not sep:
                print(f"--env needs KEY=value: {item}")
                return EXIT_FAIL
            env[key] = value
        for key in args.secret_env or []:
            env[key] = _hidden(f"{key} (hidden): ")
            forced.add(f"env/{key}")
        if args.url:
            url = _hidden("Server URL (hidden): ") if args.url == "-" else args.url
            if args.url == "-":
                forced.add("url")
            conn = conns.Connection(
                name, "http", url=url, headers=tuple(headers.items()), about=args.about or ""
            )
        else:
            parts = shlex.split(args.run)
            conn = conns.Connection(
                name,
                "stdio",
                command=parts[0],
                args=tuple(parts[1:]),
                env=tuple(env.items()),
                about=args.about or "",
            )
        problems = conns.problems({"connections": {name: conn.to_cfg()}})
        if problems:
            print("Not saved:\n- " + "\n- ".join(problems))
            return EXIT_FAIL
        values = dict(conn.fields())
        secrets = {**conns.secret_fields(conn), **{f: values[f] for f in forced if values.get(f)}}
        found = conns.Found(conn, ["you"], secrets)
        if secrets and not credstore.backend():
            print("This computer has no credential store mobile-harness can use for secrets.")
            return EXIT_FAIL
        try:
            saved = conns.save_secrets(found)
        except credstore.StoreError as exc:
            print(f"Not saved: {exc}")
            return EXIT_FAIL
        updated = deep_merge(global_cfg, {})
        updated.setdefault("connections", {})[name] = saved.to_cfg()
        config.save_global(updated)
        print(f"✓ Added {name}: {saved.shown()}")
        if secrets:
            print(f"    {len(secrets)} secret(s) in {credstore.describe()}: {', '.join(secrets)}")
            if "url" in secrets and args.url != "-":
                print("    Tip: --url - lets you type a secret URL without your shell history.")
        print(f"Check it: mobile-harness connections check {name}")
        return EXIT_OK

    # import
    found = conns.discover(root=root, have=have)
    if names:
        missing_names = [n for n in names if n not in {f.conn.name for f in found}]
        if missing_names:
            print(f"Not found in your agent CLIs: {', '.join(missing_names)}")
            return EXIT_FAIL
        found = [f for f in found if f.conn.name in names]
    if not found:
        print("No MCP servers found in your Claude Code, Codex or Antigravity settings.")
        return EXIT_OK
    for item in found:
        print(f"{item.conn.name} (from {', '.join(item.where)})")
        if item.problem:
            print(f"    not imported: {item.problem}")
            continue
        print(f"    {item.shown()}")
        for note in item.notes:
            print(f"    note: {note}")
        if item.secrets:
            store = credstore.describe() if credstore.backend() else "a credential store"
            print(f"    secrets to keep in {store}: {', '.join(item.secrets)}")
    ready = [f for f in found if not f.problem]
    if ready and not credstore.backend() and any(f.secrets for f in ready):
        left = [f.conn.name for f in ready if f.secrets]
        print(f"This computer has no credential store, so these stay out: {', '.join(left)}")
        print("On Linux, install secret-tool (libsecret-tools) and run the import again.")
        ready = [f for f in ready if not f.secrets]
    if not ready:
        return EXIT_OK
    if not args.yes:
        if not sys.stdin.isatty():
            print("\nNothing changed. Add --yes to import them.")
            return EXIT_FAIL
        ready = [
            f
            for f in ready
            if input(f"Import {f.conn.name}? [Y/n] ").strip().lower() in ("", "y", "yes")
        ]
    updated = deep_merge(global_cfg, {})
    imported = []
    for item in ready:
        try:
            conn = conns.save_secrets(item)
        except credstore.StoreError as exc:
            print(f"✗ {item.conn.name}: {exc}")
            continue
        updated.setdefault("connections", {})[conn.name] = conn.to_cfg()
        imported.append(item)
    if not imported:
        return EXIT_FAIL
    config.save_global(updated)
    print(f"✓ Imported: {', '.join(f.conn.name for f in imported)}")
    plain = sorted({w.split(" ")[0] for f in imported if f.secrets for w in f.where})
    if plain:
        print(
            f"Note: {', '.join(plain)} still keep their own copy with the secret in plain text. "
            "You can remove it there once your projects use the connection."
        )
    print("Add one to a project: mobile-harness mcp add <name>")
    return EXIT_OK


def cmd_tickets(args: argparse.Namespace) -> int:
    from . import mcp
    from .rules import generator

    root = find_project_root()
    paths = ProjectPaths(root) if root else None
    if root is None or paths is None or not paths.config.exists():
        print("Run `mobile-harness setup project` in the project first.")
        return EXIT_FAIL
    global_cfg = config.load_global()
    raw = toml_io.load(paths.config)
    if args.tickets_action == "show":
        print("\n".join(tickets.describe(root, config.effective(global_cfg, raw))))
        return EXIT_OK
    section = dict(raw.get("tickets", {})) if isinstance(raw.get("tickets"), dict) else {}
    if args.tickets_action == "set":
        given = {
            key: getattr(args, key)
            for key in ("tool", "server", "key", "language", "native", "custom")
            if getattr(args, key) is not None
        }
        if not given:
            print("Nothing to set. Use --tool, --server, --key, --language, --native or --custom.")
            return EXIT_FAIL
        if given.get("tool") == "none":
            given.update(tool="", server="")
        elif "tool" in given and given["tool"] != section.get("tool"):
            # Another tracker: its own official server (if any), and #123 keys on GitHub.
            given.setdefault("server", tickets.OFFICIAL.get(given["tool"], ""))
            if given["tool"] == "github":
                given.setdefault("key", "")
        if "key" in given:
            given["key"] = given["key"].strip().upper()
        section.update({key: value.strip() for key, value in given.items()})
    else:
        text = "" if args.clear else _text_arg(args.text)
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not lines and not args.clear:
            print("No style given. Send its lines on stdin: mobile-harness tickets style -")
            return EXIT_FAIL
        section["style"] = "\n".join(lines)
    raw["tickets"] = section
    cfg = config.effective(global_cfg, raw)
    problems = config.validate(cfg)
    if problems:
        print("Not saved:\n- " + "\n- ".join(problems))
        return EXIT_FAIL
    config.save_project(raw, paths)
    print("\n".join(tickets.describe(root, cfg)))
    agents = root / "AGENTS.md"
    if agents.exists() and generator.BEGIN in agents.read_text(encoding="utf-8"):
        generator.sync_project(root, cfg)
        print("AGENTS.md: the Lead's ticket rules are updated.")
    server = tickets.settings(cfg)["server"]
    providers = cfg.get("privacy", {}).get("allowed_providers", [])
    if server and any(server not in mcp.servers_in(root, c) for c in providers if c in mcp.FILES):
        print(f"Add it for the agents: mobile-harness mcp add {server}")
    return EXIT_OK


def cmd_board(args: argparse.Namespace) -> int:
    from .core import board

    h = flow.Harness.open()
    found = board.Board(h.paths)
    action = args.board_action or "list"
    data: object
    if action == "list":
        column = getattr(args, "column", "") or ""
        data = found.cards(column)
        text = board.describe(data, column)
    elif action == "show":
        data = found.get(args.card)
        text = board.show(data)
    elif action == "add":
        notes = _text_arg(args.notes) if args.notes is not None else ""
        data = found.add(args.title, notes=notes, column=args.column, kind=args.type)
        text = f"Added {data['id']} to {board.COLUMNS[data['column']]}: {data['title']}"
    elif action == "edit":
        notes = _text_arg(args.notes) if args.notes is not None else None
        if args.title is None and notes is None and args.type is None:
            print("Nothing to change. Use --title, --notes or --type.")
            return EXIT_FAIL
        data = found.edit(args.card, title=args.title, notes=notes, kind=args.type)
        text = f"Saved {data['id']}: {data['title']}"
    elif action == "move":
        data = found.move(args.cards, args.to)
        text = f"Moved to {board.COLUMNS[args.to]}: " + ", ".join(c["id"] for c in data)
    elif action == "remove":
        data = found.remove(args.cards)
        text = "Removed " + ", ".join(f"{c['id']} ({c['title']})" for c in data)
    else:
        try:
            items = json.loads(sys.stdin.read())
        except ValueError as exc:
            print(f"Not valid JSON ({exc}). Nothing was imported.")
            return EXIT_FAIL
        data = found.import_items(items, args.source)
        text = (
            f"Added {data['added']}, updated {data['updated']}, moved {data['moved']}, "
            f"unchanged {data['unchanged']}."
        )
    print(json.dumps(data, ensure_ascii=False, indent=2) if args.json else text)
    return EXIT_OK


def cmd_check(args: argparse.Namespace) -> int:
    """Run the zero-token gates on the current changes (against HEAD, or the task's start)."""
    from .core import snapshot
    from .detectors import run_all
    from .detectors.base import build_context
    from .platforms.android import checks as android_checks
    from .platforms.android import project as android_project

    h = flow.Harness.open(require_setup=False)
    task = h.store.active()
    if task is not None and str(task.state) == "checking":
        return _print(flow.check_step(h), args.json)
    head = snapshot.head(h.root)
    base = (
        task.base_tree
        if task and task.base_tree
        else (
            snapshot.git(h.root, "rev-parse", f"{head}^{{tree}}").stdout.strip()
            if head
            else snapshot.EMPTY_TREE
        )
    )
    tree = snapshot.write_tree(h.root)
    changed = [c.path for c in snapshot.changed_files(h.root, base, tree)]
    lines = [f"{len(changed)} changed file(s)."]
    ok = True
    if "android" in h.platforms() and not args.detectors_only:
        project = android_project.load(h.root)
        if project:
            plan = android_checks.plan_checks(
                project, changed, h.cfg.get("project", {}).get("variant", "debug")
            )
            result = android_checks.run_checks(h.root, plan)
            lines.append(result.summary())
            ok = result.status in ("PASS", "SKIPPED")
    findings = run_all(h.root, base, tree, cfg=h.cfg)
    if "android" in h.platforms():
        findings += android_checks.strings_parity(build_context(h.root, base, tree))
    from .core.report import findings_text

    lines.append("Findings:\n" + findings_text(findings, limit=40))
    ok = ok and not any(str(f.severity) == "critical" for f in findings)
    return _print(flow.StepResult(ok, "\n".join(lines)), args.json)


def cmd_approve(args: argparse.Namespace) -> int:
    root = find_project_root()
    if root is None:
        print("Run this inside the app's folder.")
        return EXIT_FAIL
    if not sys.stdin.isatty():
        print("Approvals are given by a person, in their own terminal.")
        return EXIT_FAIL
    approvals = Approvals(ProjectPaths(root).approvals)
    approvals.purge_expired()
    pending = approvals.pending()
    if not pending:
        print("Nothing is waiting for approval.")
        return EXIT_OK
    request = approvals.get(args.id) if args.id else None
    if request is None:
        for item in pending:
            print(f"{item.id}  {item.kind}: {item.action}\n          {item.reason}")
        if args.id:
            print(f"No pending approval {args.id}.")
        chosen = input("Approval id (Enter to stop): ").strip()
        request = approvals.get(chosen) if chosen else None
        if request is None:
            return EXIT_FAIL
    print(f"\nAgent:  {request.agent or 'unknown'} (task {request.task_id or '-'})")
    print(f"Action: {request.kind}: {request.action}")
    print(f"Why:    {request.reason}\n")
    code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(4))
    typed = input(f"Type {code} to allow this once (anything else refuses): ").strip().upper()
    if typed != code:
        approvals.deny(request.id)
        print("Refused.")
        return EXIT_FAIL
    if request.kind == "edit":
        approvals.grant(request.id, uses=50, ttl_s=2 * 3600)
        print("Allowed: edits to this file for the next 2 hours.")
    else:
        approvals.grant(request.id)
        print("Allowed once, for the next 15 minutes. The agent can retry now.")
    return EXIT_OK


def cmd_guard(args: argparse.Namespace) -> int:
    from .guard.hook import run_hook

    code, out, err = run_hook(args.cli, sys.stdin.read())
    if out:
        sys.stdout.write(out)
    if err:
        sys.stderr.write(err)
    return code


def cmd_rules(args: argparse.Namespace) -> int:
    from .providers import profiles as provider_profiles
    from .rules import generator

    root = find_project_root()
    global_cfg = config.load_global()
    if args.rules_action == "add":
        return _print(flow.add_rule(flow.Harness.open(), _text_arg(args.text)))
    if args.rules_action == "sync":
        if root is not None and ProjectPaths(root).config.exists():
            cfg = config.effective(global_cfg, config.load_project(ProjectPaths(root)))
            for change in generator.sync_project(root, cfg):
                print(change)
        if args.hooks:
            for name in global_cfg.get("privacy", {}).get("allowed_providers", []):
                print(f"guard installed for {name}: {generator.install_hook(name)}")
                for pid, prof_dir in provider_profiles.profile_dirs(global_cfg, name):
                    path = generator.install_hook(name, config_dir=prof_dir)
                    print(f"guard installed for {name} ({pid}): {path}")
        return EXIT_OK
    if root is not None:
        for name in generator.remove_project(root):
            print(f"removed the mobile-harness block from {name}")
    if args.hooks:
        for name in ("claude", "codex", "agy"):
            if generator.uninstall_hook(name):
                print(f"guard removed from {name}")
            for pid, prof_dir in provider_profiles.profile_dirs(global_cfg, name):
                if generator.uninstall_hook(name, config_dir=prof_dir):
                    print(f"guard removed from {name} ({pid})")
    return EXIT_OK


def _set_dotted(data: dict[str, Any], key: str, value: Any) -> None:
    node = data
    parts = key.split(".")
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value


def _get_dotted(data: dict[str, Any], key: str) -> Any:
    node: Any = data
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            raise KeyError(key)
        node = node[part]
    return node


def cmd_config(args: argparse.Namespace) -> int:
    root = find_project_root()
    paths = ProjectPaths(root) if root else None
    global_cfg = config.load_global()
    project_cfg = config.load_project(paths) if paths and paths.config.exists() else {}
    if args.config_action == "show":
        data = (
            global_cfg
            if args.scope == "global"
            else (
                project_cfg
                if args.scope == "project"
                else config.effective(global_cfg, project_cfg)
            )
        )
        print(toml_io.dumps(data))
        return EXIT_OK
    if args.config_action == "get":
        try:
            value = _get_dotted(config.effective(global_cfg, project_cfg), args.key)
        except KeyError:
            print(f"No setting {args.key}.")
            return EXIT_FAIL
        print(json.dumps(value, ensure_ascii=False))
        return EXIT_OK
    try:
        value = toml_io.loads(f"v = {args.value}")["v"]
    except ValueError:
        value = args.value
    if args.scope == "project":
        if paths is None:
            print("Not inside a project.")
            return EXIT_FAIL
        raw = toml_io.load(paths.config) if paths.config.exists() else {}
        _set_dotted(raw, args.key, value)
        problems = config.validate(config.effective(global_cfg, raw))
        if problems:
            print("Not saved:\n- " + "\n- ".join(problems))
            return EXIT_FAIL
        config.save_project(raw, paths)
    else:
        _set_dotted(global_cfg, args.key, value)
        problems = config.validate(global_cfg)
        if problems:
            print("Not saved:\n- " + "\n- ".join(problems))
            return EXIT_FAIL
        config.save_global(global_cfg)
    print(f"{args.key} = {json.dumps(value, ensure_ascii=False)}")
    return EXIT_OK


def cmd_debug(args: argparse.Namespace) -> int:
    h = flow.Harness.open(require_setup=False)
    if args.debug_action == "clean":
        print(f"Deleted {h.log.clean(0 if args.all else None)} old log file(s).")
        return EXIT_OK
    out = h.paths.dir / f"debug-report-{date.today().isoformat()}.zip"
    h.log.report(out, days=args.days, extra=flow.environment_summary())
    print(f"Wrote {out}\nSecrets and emails are removed. Read it before you share it.")
    return EXIT_OK


def cmd_coexist(args: argparse.Namespace) -> int:
    from . import coexist
    from .rules import generator

    root = find_project_root()
    if root is None:
        print("Run this inside your app's git repository.")
        return EXIT_FAIL
    if args.coexist_action == "status":
        found = coexist.detect(root)
        print("\n".join(coexist.describe(found)) or "No other agent setup found.")
        return EXIT_OK
    if not sys.stdin.isatty():
        print("This changes another tool's settings: run it in your own terminal.")
        return EXIT_FAIL
    if args.coexist_action == "resume":
        turned_on = coexist.resume_kit_hooks(root)
        print(
            f"Turned the kit's agy hooks back on: {', '.join(turned_on)}"
            if turned_on
            else "Nothing to resume: mobile-harness had not paused any hooks."
        )
        return EXIT_OK
    found = coexist.detect(root)
    if not found.kit:
        print(f"The older {coexist.KIT} kit is not installed here.")
        return EXIT_FAIL
    if not generator.hook_installed("agy"):
        print(
            "Install the mobile-harness guard in agy first, so agy is never left without one: "
            "mobile-harness rules sync --hooks"
        )
        return EXIT_FAIL
    paused = coexist.pause_kit_hooks(root)
    print(
        f"Paused the kit's agy hooks: {', '.join(paused)}"
        if paused
        else "The kit's agy hooks are already off."
    )
    return EXIT_OK


def cmd_uninstall(args: argparse.Namespace) -> int:
    import shutil

    from . import coexist
    from .rules import generator

    root = find_project_root()
    if root is not None:
        for name in generator.remove_project(root):
            print(f"removed the mobile-harness block from {name}")
        from . import mcp

        for name in mcp.remove_all(root):
            print(f"removed the MCP servers mobile-harness added from {name}")
        from . import accounts

        given_back = accounts.plan(root, None)
        if given_back.changes:
            accounts.apply(root, given_back)
            print("gave back this repository's own git name, email and credentials")
        turned_on = coexist.resume_kit_hooks(root)
        if turned_on:
            print(f"turned the {coexist.KIT} kit's agy hooks back on: {', '.join(turned_on)}")
        if args.purge:
            from . import credstore, testaccounts

            removed = testaccounts.remove_all(root)
            if removed:
                print(f"deleted {removed} test account password(s) from {credstore.describe()}")
            shutil.rmtree(ProjectPaths(root).dir, ignore_errors=True)
            print("deleted .mobile-harness/")
    if args.hooks:
        from .providers import profiles as provider_profiles

        global_cfg = config.load_global()
        for name in ("claude", "codex", "agy"):
            if generator.uninstall_hook(name):
                print(f"guard removed from {name}")
            for pid, prof_dir in provider_profiles.profile_dirs(global_cfg, name):
                if generator.uninstall_hook(name, config_dir=prof_dir):
                    print(f"guard removed from {name} ({pid})")
    print("Done. To remove the program itself: pipx uninstall mobile-harness")
    return EXIT_OK


# ---- parser ---------------------------------------------------------------------------------


def cmd_ui(args: argparse.Namespace) -> int:
    from .ui.server import launch

    return launch(args.port, serve=args.serve, browser=not args.no_browser)


BOARD_HELP = """\
import reads a JSON list on stdin, one object per ticket:
  [{"key": "SR-12", "title": "...", "status": "In progress", "type": "Bug",
    "sprint": "...", "url": "https://...", "notes": "..."}]
Only title is required. Use the tracker's own words for status: the board picks the column.
Importing the same key again updates its card. Import at most 50 tickets at a time.

To work on a card, start the task with it: mobile-harness task new "<title>" --card B3
"""


def _board_parser(sub: argparse._SubParsersAction) -> None:
    from .core.board import COLUMNS, KINDS

    columns = list(COLUMNS)
    cmd = sub.add_parser(
        "board",
        help="this project's task board: backlog, to do, in progress, done",
        epilog=BOARD_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cmd.add_argument("--column", choices=columns, help="show one column")
    cmd.add_argument("--json", action="store_true")
    cmd.set_defaults(func=cmd_board)
    actions = cmd.add_subparsers(dest="board_action", metavar="<action>")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    listed = actions.add_parser("list", help="the whole board (default)", parents=[common])
    listed.add_argument("--column", choices=columns, default=argparse.SUPPRESS)
    show = actions.add_parser("show", help="one card", parents=[common])
    show.add_argument("card")
    add = actions.add_parser("add", help="add a card", parents=[common])
    add.add_argument("title")
    add.add_argument("--notes", help="details; '-' reads them from stdin")
    add.add_argument("--column", choices=columns, default="todo")
    add.add_argument("--type", choices=KINDS, default="task")
    edit = actions.add_parser("edit", help="change a card's text", parents=[common])
    edit.add_argument("card")
    edit.add_argument("--title")
    edit.add_argument("--notes", help="details; '-' reads them from stdin")
    edit.add_argument("--type", choices=KINDS)
    move = actions.add_parser("move", help="move cards to a column", parents=[common])
    move.add_argument("cards", nargs="+", metavar="card")
    move.add_argument("--to", choices=columns, required=True)
    remove = actions.add_parser("remove", help="delete cards", parents=[common])
    remove.add_argument("cards", nargs="+", metavar="card")
    imported = actions.add_parser(
        "import",
        help="add or update cards from tickets (JSON on stdin)",
        epilog=BOARD_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        parents=[common],
    )
    imported.add_argument("input", nargs="?", choices=["-"], default="-")
    imported.add_argument(
        "--from", dest="source", default="", help="the tracker, like zoho-sprints or linear"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mobile-harness",
        description="The safety and quality harness for AI coding agents on mobile apps.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    ui = sub.add_parser("ui", help="open the local virtual office")
    ui.add_argument("--port", type=int, default=0, help="loopback port (default: automatic)")
    ui.add_argument("--no-browser", action="store_true", help="print the private link only")
    ui.add_argument("--serve", action="store_true", help="print the desktop JSON handshake")
    ui.set_defaults(func=cmd_ui)

    setup = sub.add_parser("setup", help="set up this machine or this project (interactive)")
    setup.add_argument("scope", choices=["global", "project"])
    setup.set_defaults(func=cmd_setup)

    doctor = sub.add_parser("doctor", help="check that everything is installed and wired")
    doctor.add_argument("--global-only", action="store_true")
    doctor.add_argument("--project-only", action="store_true")
    doctor.set_defaults(func=cmd_doctor)

    sub.add_parser("detect", help="show the platforms this project uses").set_defaults(
        func=cmd_detect
    )
    sub.add_parser("scan", help="write .mobile-harness/understanding.md").set_defaults(
        func=cmd_scan
    )
    arch = sub.add_parser(
        "architecture",
        aliases=["arch"],
        help="the architecture new code follows, and the profiles to choose from",
    )
    arch.add_argument("arch_action", nargs="?", choices=["show", "list", "profile"], default="show")
    arch.add_argument("name", nargs="?", help="profile: <platform>/<id>, e.g. android/mvi")
    arch.set_defaults(func=cmd_architecture)
    models = sub.add_parser("models", help="the models each role uses, and the allowed list")
    models.add_argument("models_action", nargs="?", choices=["show", "refresh"], default="show")
    models.set_defaults(func=cmd_models)
    skills_cmd = sub.add_parser(
        "skills", help="official agent skills for this project: reviewed, pinned and checked"
    )
    skills_cmd.add_argument(
        "skills_action",
        nargs="?",
        choices=["list", "add", "update", "remove", "check"],
        default="list",
    )
    skills_cmd.add_argument("names", nargs="*", help="skill names, as `skills list` shows them")
    skills_cmd.add_argument(
        "--recommended", action="store_true", help="add: the skills that fit this project"
    )
    skills_cmd.add_argument("--yes", action="store_true", help="do not ask before changing")
    skills_cmd.set_defaults(func=cmd_skills)
    mcp_cmd = sub.add_parser(
        "mcp", help="MCP servers for the agent CLIs: one definition, written for each CLI"
    )
    mcp_cmd.add_argument(
        "mcp_action",
        nargs="?",
        choices=["list", "add", "remove", "check", "run", "serve"],
        default="list",
    )
    mcp_cmd.add_argument("names", nargs="*", help="server names, as `mcp list` shows them")
    mcp_cmd.add_argument(
        "--recommended", action="store_true", help="add: the servers that fit this project"
    )
    mcp_cmd.add_argument("--yes", action="store_true", help="do not ask before changing")
    mcp_cmd.set_defaults(func=cmd_mcp)
    account = sub.add_parser(
        "account", help="GitHub accounts: the name, email and key each project uses"
    )
    account.add_argument(
        "account_action",
        nargs="?",
        choices=["list", "add", "remove", "use", "check"],
        default="list",
    )
    account.add_argument("id", nargs="?", help="your name for the account, e.g. work; use: none")
    account.add_argument("--login", help="add: the GitHub user name")
    account.add_argument("--name", help="add: the name on commits")
    account.add_argument("--email", help="add: the email on commits")
    account.add_argument("--ssh-key", help="add: the private key for SSH remotes")
    account.add_argument("--host", default="github.com", help="add: the GitHub host")
    account.add_argument("--yes", action="store_true", help="use: do not ask before changing")
    account.set_defaults(func=cmd_account)
    profiles_cmd = sub.add_parser(
        "profiles",
        help="agent CLI accounts and profiles (saved globally, picked per project)",
    )
    profiles_cmd.add_argument(
        "profiles_action",
        nargs="?",
        choices=["list", "add", "remove", "use", "check"],
        default="list",
    )
    profiles_cmd.add_argument("provider", nargs="?", choices=list(PROVIDERS))
    profiles_cmd.add_argument(
        "id", nargs="?", help="profile name (e.g. personal, work); use: default or none"
    )
    profiles_cmd.add_argument(
        "--dir", help="add: CLAUDE_CONFIG_DIR or CODEX_HOME folder (empty for CLI default)"
    )
    profiles_cmd.add_argument("--email", help="add: expected/confirmed account email")
    profiles_cmd.add_argument(
        "--default", action="store_true", help="add: make this the global default for the CLI"
    )
    profiles_cmd.add_argument(
        "--scope",
        choices=["project", "global"],
        help="use: apply to this project (default) or globally",
    )
    profiles_cmd.set_defaults(func=cmd_profiles)
    providers_cmd = sub.add_parser(
        "providers", help="check agent CLI auth/cooldown status or clear a cooldown"
    )
    providers_cmd.add_argument(
        "providers_action", nargs="?", choices=["status", "reset"], default="status"
    )
    providers_cmd.add_argument("provider", nargs="?", choices=list(PROVIDERS))
    providers_cmd.add_argument("--profile", help="reset: only clear this profile's cooldown")
    providers_cmd.set_defaults(func=cmd_providers)
    for cli_name in PROVIDERS:
        shortcut = sub.add_parser(
            cli_name,
            help=f"view, add, or switch {cli_name} accounts (interactive menu or direct switch)",
        )
        shortcut.add_argument(
            "profile",
            nargs="?",
            help="optional profile name to switch immediately (or 'default' / 'none')",
        )
        shortcut.add_argument(
            "--global",
            dest="global_scope",
            action="store_true",
            help="switch the global default instead of this project",
        )
        shortcut.set_defaults(func=cmd_provider_shortcut, provider_name=cli_name)
    connect_cmd = sub.add_parser(
        "connect",
        help="show and manage all connected accounts and MCP services (also: harness <service>)",
    )
    connect_cmd.add_argument(
        "service",
        nargs="?",
        help="service or connection name (e.g. linear, github, sentry, notion, claude)",
    )
    connect_cmd.add_argument(
        "target",
        nargs="?",
        help="optional account/variant to switch to immediately (or 'on' / 'off' / 'none')",
    )
    connect_cmd.add_argument(
        "--global",
        dest="global_scope",
        action="store_true",
        help="for AI providers: switch global default instead of this project",
    )
    connect_cmd.set_defaults(func=cmd_connect)
    credential = sub.add_parser("git-credential", help=argparse.SUPPRESS)
    credential.add_argument("--host", required=True)
    credential.add_argument("--login", required=True)
    credential.add_argument("operation", nargs="?", default="get")
    credential.set_defaults(func=cmd_git_credential)
    conn_cmd = sub.add_parser(
        "connections",
        help="your own MCP servers: imported from the agent CLIs, secrets in your keychain",
    )
    conn_cmd.add_argument(
        "connections_action",
        nargs="?",
        choices=["list", "import", "add", "remove", "secret", "check"],
        default="list",
    )
    conn_cmd.add_argument("names", nargs="*", help="connection names (secret: the secret name)")
    conn_cmd.add_argument("--url", help="add: a remote server's URL, or '-' to type it hidden")
    conn_cmd.add_argument("--run", help="add: the command that starts a local server")
    conn_cmd.add_argument(
        "--header", action="append", help="add: 'Name: value', or Name to type it hidden"
    )
    conn_cmd.add_argument("--env", action="append", help="add: KEY=value for a local server")
    conn_cmd.add_argument("--secret-env", action="append", help="add: KEY, typed hidden")
    conn_cmd.add_argument("--about", help="add: one line on what it is for")
    conn_cmd.add_argument("--yes", action="store_true", help="import: do not ask for each")
    conn_cmd.set_defaults(func=cmd_connections)
    tickets_cmd = sub.add_parser(
        "tickets", help="where this project's tickets are, and how they are written"
    )
    tickets_cmd.add_argument(
        "tickets_action", nargs="?", choices=["show", "set", "style"], default="show"
    )
    tickets_cmd.add_argument("text", nargs="?", help="style: the lines, or - to read stdin")
    tickets_cmd.add_argument("--tool", choices=[*tickets.TOOLS, "none"])
    tickets_cmd.add_argument("--server", help="the MCP server that reads them ('' for none)")
    tickets_cmd.add_argument("--key", help="the ticket key prefix, like SR in SR-123")
    tickets_cmd.add_argument("--language", choices=list(tickets.LANGUAGES))
    tickets_cmd.add_argument("--native", help="the other language, for mixed or native")
    tickets_cmd.add_argument("--custom", help="your own rule, for --language custom")
    tickets_cmd.add_argument("--clear", action="store_true", help="style: forget the saved style")
    tickets_cmd.set_defaults(func=cmd_tickets)
    _board_parser(sub)
    ta_cmd = sub.add_parser(
        "test-accounts",
        aliases=["test-account"],
        help="logins on a test server for agent device tests (passwords in your keychain)",
    )
    ta_cmd.add_argument(
        "ta_action", nargs="?", choices=["list", "add", "remove"], default="list", metavar="action"
    )
    ta_cmd.add_argument("names", nargs="*", help="test account names, like qa")
    ta_cmd.add_argument("--username", help="add: the user name the app asks for")
    ta_cmd.add_argument("--note", help="add: what the account is for, in one line")
    ta_cmd.add_argument("--yes", action="store_true", help="add: do not ask before changing")
    ta_cmd.set_defaults(func=cmd_test_accounts)
    flows_cmd = sub.add_parser(
        "flows", help="Maestro flows: the device regression suite in .maestro/ (zero tokens)"
    )
    flows_cmd.add_argument(
        "flows_action", nargs="?", choices=["list", "keep", "run"], default="list", metavar="action"
    )
    flows_cmd.add_argument("--platform", choices=["android", "ios"], help="run: which app")
    flows_cmd.set_defaults(func=cmd_flows)
    metrics_cmd = sub.add_parser(
        "metrics", help="what finished tasks cost: tokens, QA fails, work sent back, time"
    )
    metrics_cmd.add_argument("--last", type=int, default=0, help="only the last N tasks")
    metrics_cmd.add_argument("--json", action="store_true")
    metrics_cmd.set_defaults(func=cmd_metrics)
    scenarios_cmd = sub.add_parser(
        "scenarios", help="each task as a story: what you asked, what the team did, the outcome"
    )
    scenarios_cmd.add_argument("task", nargs="?", default="", help="a task id, or its start")
    scenarios_cmd.add_argument("--last", type=int, default=0, help="only the last N tasks")
    scenarios_cmd.add_argument("--json", action="store_true")
    scenarios_cmd.set_defaults(func=cmd_scenarios)
    problems_cmd = sub.add_parser(
        "problems", help="what went wrong across tasks, to improve the harness and the team"
    )
    problems_cmd.add_argument("--last", type=int, default=0, help="list the last N problems")
    problems_cmd.add_argument("--json", action="store_true")
    problems_cmd.set_defaults(func=cmd_problems)
    lessons_cmd = sub.add_parser(
        "lessons", help="problems that keep coming back, as rules for the agents (with your OK)"
    )
    lessons_cmd.add_argument("lessons_action", nargs="?", choices=["add", "keep"], default=None)
    lessons_cmd.add_argument("key", nargs="?", default="", help="the lesson, as listed")
    lessons_cmd.set_defaults(func=cmd_lessons)
    eval_cmd = sub.add_parser(
        "eval", help="golden tasks on fixture apps (from a clone of the mobile-harness repo)"
    )
    eval_cmd.add_argument(
        "eval_action",
        choices=["list", "gates", "run", "report"],
        metavar="action",
        help="list | gates (no tokens) | run (spends tokens) | report",
    )
    eval_cmd.add_argument("files", nargs="*", help="report: result files or folders")
    eval_cmd.add_argument("--dir", help="the evals folder (default: ./evals)")
    eval_cmd.add_argument("--task", action="append", help="only this golden task (repeatable)")
    eval_cmd.add_argument("--variant", default="team,solo", help="run: comma-separated variants")
    eval_cmd.add_argument("--repeat", type=int, default=1, help="run: runs per task and variant")
    eval_cmd.add_argument("--provider", help="run: the provider of the single-provider variants")
    eval_cmd.add_argument(
        "--setup",
        choices=["defaults", "minimal"],
        default="defaults",
        help="run: set each app up with setup's defaults, or settings only (no installs)",
    )
    eval_cmd.add_argument("--out", help="run: the results folder (default: <evals>/results)")
    eval_cmd.add_argument("--keep", action="store_true", help="keep the app copies and logs")
    eval_cmd.add_argument("--yes", action="store_true", help="run: do not ask before starting")
    eval_cmd.add_argument("--json", action="store_true", help="gates: also print JSON")
    eval_cmd.set_defaults(func=cmd_eval)
    map_cmd = sub.add_parser(
        "map", help="the code map: where code is, built on this computer with no AI (Graphify)"
    )
    map_cmd.add_argument(
        "map_action",
        nargs="?",
        choices=["show", "on", "off", "update", "install", *codemap.LOOKUPS],
        default="show",
        metavar="action",
        help="show, on, off, update, install, or a lookup: " + ", ".join(codemap.LOOKUPS),
    )
    map_cmd.add_argument("words", nargs="*", help="lookups: a name, a file, or a question")
    map_cmd.add_argument("--depth", type=int, help="callers, affected, query: how many steps")
    map_cmd.add_argument("--budget", type=int, help="query: the most tokens in the answer")
    map_cmd.set_defaults(func=cmd_map)
    lsp_cmd = sub.add_parser(
        "lsp", help="language server plugins for Claude Code: errors after each edit"
    )
    lsp_cmd.add_argument("lsp_action", nargs="?", choices=["list", "add", "remove"], default="list")
    lsp_cmd.add_argument("names", nargs="*", help="plugin names, as `lsp list` shows them")
    lsp_cmd.set_defaults(func=cmd_lsp)
    check = sub.add_parser("check", help="run the zero-token checks on the current changes")
    check.add_argument("--detectors-only", action="store_true", help="skip the build")
    check.add_argument("--json", action="store_true")
    check.set_defaults(func=cmd_check)

    task = sub.add_parser("task", help="the task flow (used by the Lead)")
    task.set_defaults(func=cmd_task)
    tsub = task.add_subparsers(dest="task_action", metavar="<action>", required=True)
    new = tsub.add_parser("new", help="start a task")
    new.add_argument("title")
    new.add_argument("--type", choices=[t.value for t in TaskType], default="feature")
    new.add_argument("--size", choices=[s.value for s in Size], default="M")
    new.add_argument("--request", help="the user's request; '-' reads it from stdin")
    new.add_argument("--on-dirty", choices=["continue", "abort"])
    new.add_argument("--pr", type=int, help="review this pull request (diff only)")
    new.add_argument("--card", help="the board card this task works on, like B3")
    step = tsub.add_parser("step", help="run one step")
    step.add_argument("step", choices=["plan", "implement", "check", "qa"])
    run = tsub.add_parser("run", help="run the team until the task needs the user")
    run.add_argument("--background", action="store_true")
    status = tsub.add_parser("status", help="where the task is")
    status.add_argument("--wait", type=float, default=0, help="wait up to N seconds for news")
    show = tsub.add_parser("show", help="show a task file")
    show.add_argument("what", choices=["request", "plan", "questions", "qa", "findings", "device"])
    for name, help_text in (
        ("answer", "the user's answers to the Planner"),
        ("revise", "the user's feedback on the plan"),
        ("change", "a change the user asks for after review"),
    ):
        item = tsub.add_parser(name, help=help_text)
        item.add_argument("text", nargs="?", default="-", help="text, or '-' for stdin")
    tsub.add_parser("approve", help="the user approved the plan")
    tsub.add_parser("report", help="the review pack")
    tested = tsub.add_parser("tested", help="who tested the change on a device")
    tested.add_argument("--by", required=True, choices=list(VERIFIED_BY))
    waive = tsub.add_parser("waive", help="the user accepts a finding or a failed QA")
    waive.add_argument("item", help="'qa' or detector:file:line")
    waive.add_argument("--reason", required=True)
    close = tsub.add_parser("close", help="finish the task")
    close.add_argument("--commit", dest="commit", action="store_true")
    close.add_argument("-m", "--message")
    close.add_argument("--on-my-responsibility", action="store_true")
    push = tsub.add_parser("push", help="push the branch (needs the user's approval)")
    push.add_argument("--on-my-responsibility", action="store_true")
    rollback = tsub.add_parser("rollback", help="undo the agents' changes")
    rollback.add_argument("--dry-run", action="store_true")
    tsub.add_parser("retry", help="the user asked to try again after the task stopped")
    tsub.add_parser("cancel", help="stop the task without changing files")
    budget = tsub.add_parser("budget", help="add tokens to the task budget")
    budget.add_argument("tokens", type=int)
    model = tsub.add_parser("model", help="the model a role uses for this task, with a reason")
    model.add_argument("role", choices=list(ROLES))
    model.add_argument(
        "model",
        help="a model from the allowed list, as <provider>:<model> or "
        "<model>; 'default' undoes the choice",
    )
    model.add_argument("--reason", required=True, help="one line: why this model")
    model.add_argument(
        "--user-choice",
        action="store_true",
        help="the user asked for a model outside the allowed list (the guard asks them)",
    )
    tsub.add_parser(
        "include-edits", help="keep the user's own edits in the task (checked and reviewed)"
    )
    device_test = tsub.add_parser(
        "device-test", help="an agent tries the finished change on a device (the user asked)"
    )
    device_test.add_argument("--note", help="what the user wants tried; '-' reads stdin")
    device_test.add_argument("--platform", choices=list(flow.DEVICE_TEST_PLATFORMS))
    device_test.add_argument("--stop", action="store_true", help="stop a device test")
    tsub.add_parser("history", help="finished tasks")
    for item in tsub.choices.values():
        item.add_argument("--json", action="store_true", help=argparse.SUPPRESS)

    approve = sub.add_parser("approve", help="approve a blocked action (you, in your terminal)")
    approve.add_argument("id", nargs="?")
    approve.set_defaults(func=cmd_approve)

    guard = sub.add_parser("guard", help="the pre-tool hook (called by the agent CLIs)")
    guard.add_argument("cli", choices=["claude", "codex", "agy"])
    guard.set_defaults(func=cmd_guard)

    rules = sub.add_parser("rules", help="the Lead's instructions, project rules and hooks")
    rules.add_argument("rules_action", choices=["sync", "add", "remove"])
    rules.add_argument("text", nargs="?", default="-", help="add: the rule, or '-' for stdin")
    rules.add_argument("--hooks", action="store_true", help="also the guard hooks in each CLI")
    rules.set_defaults(func=cmd_rules)

    cfg = sub.add_parser("config", help="show or change settings")
    cfg.add_argument("config_action", choices=["show", "get", "set"])
    cfg.add_argument("key", nargs="?")
    cfg.add_argument("value", nargs="?")
    cfg.add_argument("--scope", choices=["global", "project", "effective"], default=None)
    cfg.set_defaults(func=cmd_config)

    debug = sub.add_parser("debug", help="the local debug log")
    debug.add_argument("debug_action", choices=["report", "clean"])
    debug.add_argument("--days", type=int, default=3)
    debug.add_argument("--all", action="store_true", help="clean: delete every log file")
    debug.set_defaults(func=cmd_debug)

    coexist_cmd = sub.add_parser(
        "coexist", help="other agent setups in this project, such as the older Android kit"
    )
    coexist_cmd.add_argument(
        "coexist_action", nargs="?", choices=["status", "pause", "resume"], default="status"
    )
    coexist_cmd.set_defaults(func=cmd_coexist)

    uninstall = sub.add_parser("uninstall", help="remove what mobile-harness added")
    uninstall.add_argument("--hooks", action="store_true", help="also the guard hooks")
    uninstall.add_argument("--purge", action="store_true", help="also delete .mobile-harness/")
    uninstall.set_defaults(func=cmd_uninstall)
    return parser


def _subcommands(parser: argparse.ArgumentParser) -> set[str]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return set(action.choices)
    return set()


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and not raw_argv[0].startswith("-") and raw_argv[0] not in _subcommands(parser):
        from .mcp import connect

        if connect.matches_service(raw_argv[0], root=find_project_root()):
            raw_argv = ["connect", *raw_argv]
    args = parser.parse_args(raw_argv)
    if args.command is None:
        parser.print_help()
        return EXIT_OK
    if args.command == "config":
        if args.config_action in ("get", "set") and not args.key:
            parser.error("config get/set needs a key")
        if args.config_action == "set" and args.value is None:
            parser.error("config set needs a value")
        if args.scope is None:
            project_only = (args.key or "").startswith("architecture.")
            args.scope = (
                "effective"
                if args.config_action == "show"
                else "project"
                if project_only
                else "global"
            )
        if args.config_action == "set" and args.scope == "effective":
            args.scope = "global"
    try:
        return int(args.func(args))
    except (flow.HarnessError, TaskError) as exc:
        print(str(exc))
        return EXIT_FAIL
    except KeyboardInterrupt:
        print("Stopped.")
        return 130
    except Exception as exc:  # report briefly; the details go to the debug log
        _log_crash(exc)
        print(
            f"mobile-harness hit an unexpected error: {exc}\n"
            "Details are in the debug log (mobile-harness debug report)."
        )
        return EXIT_FAIL


def _log_crash(exc: Exception) -> None:
    try:
        from .debuglog import DebugLog

        root = find_project_root()
        if root is not None:
            DebugLog(ProjectPaths(root).debug).event(
                "error", error=repr(exc), trace=traceback.format_exc()[-4000:]
            )
    except Exception:  # never fail while reporting a failure
        pass
