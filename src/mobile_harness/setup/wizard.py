"""The setup questions. Every answer can be changed later with `mobile-harness setup`
again or `mobile-harness config set`. There is no quick mode: each choice matters."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .. import coexist, config
from ..config.schema import DEFAULT_GLOBAL, DEFAULT_PROJECT, PROVIDERS, TESTERS, deep_merge
from ..core import snapshot
from ..paths import ProjectPaths, global_config_path
from ..platforms.android import project as android_project
from ..platforms.detect import detect
from ..providers import REGISTRY
from ..rules import generator
from ..scan import scan
from .prompts import Prompter

ROLE_HELP = {
    "planner": "Planner (reads the code, asks questions, writes the plan)",
    "implementer": "Implementer (writes the code)",
    "qa": "QA (reviews the change; best from a different vendor than the Implementer)",
}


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

    if p.choose(
        "Models: who picks?",
        ["we pick (recommended defaults, editable later)", "I pick each model"],
    ).startswith("I pick"):
        for provider in allowed:
            for role in ROLE_HELP:
                for size in ("S", "M", "L"):
                    current = cfg["models"][provider][role][size]
                    cfg["models"][provider][role][size] = p.text(
                        f"Model for {provider} as {role}, size {size} (empty = the CLI default)",
                        current,
                    )

    cfg["device"]["tester"] = p.choose(
        "Who tests changes on a device by default?", list(TESTERS), cfg["device"]["tester"]
    )
    cfg["git"]["allow_commit"] = p.confirm(
        "May the harness commit a finished task after you approve it?",
        cfg["git"]["allow_commit"],
    )
    cfg["git"]["allow_push"] = p.confirm(
        "May the harness push after you approve it in your terminal?", cfg["git"]["allow_push"]
    )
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
        if p.confirm(
            f"Install the safety guard in {name}? It edits {target} (a backup is kept).", True
        ):
            try:
                generator.install_hook(name)
                p.say(f"  guard installed for {name}")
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

    if "android" in platforms:
        project = android_project.load(root)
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
        locales = sorted(
            {
                path.parent.name.removeprefix("values-")
                for path in root.glob("*/src/main/res/values-*/strings.xml")
            }
        )
        cfg["locales"]["supported"] = ["en", *[loc for loc in locales if loc != "en"]]
        if locales:
            p.say(f"Translations found: {', '.join(locales)}. New strings must exist in each.")

    cfg["project"]["backend_env"] = p.text(
        "Which backend should agents use when they run the app? (never production)",
        cfg["project"].get("backend_env", "staging"),
    )
    if p.confirm("Run lint in the checks? (slower, catches more)", True):
        done = ["compile", "lint", "impacted_tests", "detectors"]
    else:
        done = ["compile", "impacted_tests", "detectors"]
    cfg["checks"]["definition_of_done"] = done

    global_cfg = config.load_global()
    allowed = global_cfg.get("privacy", {}).get("allowed_providers", list(PROVIDERS))
    if p.confirm(f"May all of these see this project's code: {', '.join(allowed)}?", True):
        cfg.setdefault("privacy", {})["allowed_providers"] = allowed
    else:
        cfg.setdefault("privacy", {})["allowed_providers"] = p.order(
            "Which ones may?", allowed, allowed[:1]
        )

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
    scan(root)
    p.say(f"Wrote {paths.understanding}")
    if p.confirm("Add the Lead's instructions to AGENTS.md and CLAUDE.md?", True):
        merged = config.effective(global_cfg, cfg)
        for change in generator.sync_project(root, merged):
            p.say(f"  {change}")
    p.say("Done. Run `mobile-harness doctor` to check everything.")
    return cfg
