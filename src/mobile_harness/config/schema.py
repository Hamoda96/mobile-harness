"""Default settings, merging rules and validation for global and project config."""

from __future__ import annotations

import copy
from typing import Any

from .. import architecture

SCHEMA_VERSION = 1
PROVIDERS = ("claude", "codex", "agy")
ROLES = ("planner", "implementer", "qa")
SIZES = ("S", "M", "L")
EFFICIENCY_MODES = ("auto", "fast", "balanced", "thorough")
TESTERS = ("user", "agent", "both", "checks_only")

# Vendors behind each provider CLI. Cross-vendor review compares vendors, not CLIs.
VENDOR = {"claude": "anthropic", "codex": "openai", "agy": "google"}

DEFAULT_SECRETS = [
    "local.properties",
    "**/local.properties",
    "keystore.properties",
    "**/keystore.properties",
    "secrets.properties",
    "**/secrets.properties",
    "**/google-services.json",
    "**/GoogleService-Info.plist",
    ".env",
    ".env.*",
    "**/.env",
    "**/.env.*",
    "**/*.keystore",
    "**/*.jks",
    "**/*.p12",
    "**/*.p8",
    "**/*.pem",
    "**/*.mobileprovision",
    "**/Secrets.xcconfig",
    "**/*.secrets.xcconfig",
]

DEFAULT_PROTECTED = [
    "**/build.gradle",
    "**/build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
    "gradle.properties",
    "gradle/libs.versions.toml",
    "gradle/wrapper/**",
    "build-logic/**",
    "buildSrc/**",
    "**/AndroidManifest.xml",
    "**/proguard-rules.pro",
    "**/Info.plist",
    "**/*.entitlements",
    "**/PrivacyInfo.xcprivacy",
    "**/Podfile",
    "**/Package.swift",
    "pubspec.yaml",
    "package.json",
    "app.json",
    "app.config.js",
    "app.config.ts",
    "eas.json",
    ".github/**",
    "fastlane/**",
]

DEFAULT_GENERATED = [
    "**/build/**",
    "**/generated/**",
    "**/.dart_tool/**",
    "**/*.g.dart",
    "**/*.freezed.dart",
    "**/*.mocks.dart",
    "**/DerivedData/**",
    "**/Pods/**",
    "**/node_modules/**",
]

DEFAULT_GLOBAL: dict[str, Any] = {
    "schema_version": SCHEMA_VERSION,
    "lead": {"provider": "claude", "name": "Lead", "language": "en"},
    "roles": {
        "planner": {"providers": ["claude", "codex", "agy"]},
        "implementer": {"providers": ["agy", "claude", "codex"]},
        "qa": {"providers": ["codex", "claude", "agy"]},
    },
    # models.<provider>.<role>.<size> = model name. Empty means "the CLI's default".
    "models": {
        provider: {role: {size: "" for size in SIZES} for role in ROLES} for provider in PROVIDERS
    },
    # allowed_models.<provider> = the models the Lead may pick for a role, with a reason.
    "allowed_models": {provider: [] for provider in PROVIDERS},
    # router.step_up: after a failed fix or QA the Implementer moves one step up (a
    # stronger allowed model on router.ladder.<provider>, weakest first, or more effort).
    "router": {"step_up": True, "ladder": {}},
    # Token budget caps are off by default (spend is still tracked and shown per agent).
    # Set budget.enabled = true to enforce a hard stop when budget.<S|M|L> (> 0) is reached.
    "budget": {"enabled": False, "S": 60000, "M": 400000, "L": 1200000},
    # Token efficiency preset:
    # - auto: analyzes task size, scope & risk (0 tokens) to pick fast / balanced / thorough
    # - fast: zero-token gates instead of QA on S and M while no risk is found (lowest
    #   tokens). A medium task still shows you a plan first, and a risk always gets QA.
    # - balanced: Zero-MCP sub-agents + delta resume + compact diffs + Planner/QA on M/L
    # - thorough: full cross-vendor QA + full diffs + high/default effort
    "efficiency": {"mode": "balanced"},
    "limits": {
        "qa_rounds": 2,
        "build_fix_attempts": 3,
        "question_rounds": 3,
        "agent_timeout_min": 30,
        "build_timeout_min": 20,
    },
    "device": {
        "tester": "user",
        "smoke_launch": False,  # after the checks: install, open the app, look for a crash
        "smoke_seconds": 8,
        "crash_capture": False,  # read the app's crashes while you test a change
        "serial": "",  # which device, when several are connected
        "session_minutes": 30,  # how long an agent's device test may use the device
        "maestro_regression": True,  # run the project's .maestro/ flows before a device test
        "maestro_account": "",  # the test account the login subflow uses ("" = the first)
    },
    # git.account: the GitHub account a project uses ("" = the computer's own git identity).
    "git": {"allow_commit": False, "allow_push": False, "account": ""},
    "debug": {"enabled": True, "retention_days": 14},
    "privacy": {"allowed_providers": list(PROVIDERS)},
    # accounts.<id> = {login, name, email, host, ssh_key}. No tokens: gh keeps them.
    "accounts": {},
    # provider_profiles.<provider>.<id> = {dir, email}. Tokens stay in each CLI, never here.
    "provider_profiles": {provider: {} for provider in PROVIDERS},
    # providers.<provider> = default profile id for that CLI ("" = CLI default).
    "providers": {provider: "" for provider in PROVIDERS},
    # connections.<name> = your own MCP server; secrets are references (secret:<name>).
    "connections": {},
}

# The zero-token checks a change must pass before QA. style and screenshots run only when
# the project has the tools; screenshot differences are shown, never enforced.
DEFAULT_DONE = ("compile", "lint", "impacted_tests", "style", "screenshots", "detectors")

DEFAULT_PROJECT: dict[str, Any] = {
    "schema_version": SCHEMA_VERSION,
    "project": {"platforms": [], "variant": "debug", "backend_env": "staging"},
    "paths": {
        "secrets": list(DEFAULT_SECRETS),
        "protected": list(DEFAULT_PROTECTED),
        "generated": list(DEFAULT_GENERATED),
    },
    "locales": {"supported": ["en"]},
    "checks": {"definition_of_done": list(DEFAULT_DONE)},
    # iOS: the scheme checks build and test ("" = the app's scheme) and the simulator
    # ("" = an iPhone on the newest iOS).
    "ios": {"scheme": "", "simulator": ""},
    # React Native device tests and smoke launch: "release" (the JavaScript is bundled) or
    # "debug" (needs Metro running).
    "react_native": {"device_build": "release"},
    # Only for eval runs (mobile-harness eval run sets it): parts of the team to turn off,
    # to measure what each one is worth: planner, qa, checks, skills, code_map.
    "eval": {"off": []},
    # architecture.<platform> = a profile id, or "existing" for the project's own pattern.
    "architecture": {},
    # Where this project's tickets are and how they are written (see docs/tickets.md).
    "tickets": {
        "tool": "",  # linear, jira, zoho-sprints, github, youtrack, other; "" = none
        "server": "",  # the MCP server the Lead reads them with ("" = gh, or you paste them)
        "key": "",  # the ticket key prefix, like SR in SR-123
        "language": "english",  # english, mixed (title English), native, custom
        "native": "",  # the other language, for mixed and native
        "custom": "",  # your own rule, for custom
        "style": "",  # how the team writes tickets, summed up by the Lead with your OK
    },
    # The code map (Graphify, on this computer, code only, no AI): see docs/code-map.md.
    "map": {"enabled": False},
}


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Return a new dict: `override` wins; nested tables are merged key by key."""
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def validate(cfg: dict[str, Any]) -> list[str]:
    """Return human-readable problems. An empty list means the config is valid."""
    problems: list[str] = []
    lead = cfg.get("lead", {})
    if lead.get("provider") not in PROVIDERS:
        problems.append(f"lead.provider must be one of {', '.join(PROVIDERS)}")
    allowed = cfg.get("privacy", {}).get("allowed_providers", list(PROVIDERS))
    for name in allowed:
        if name not in PROVIDERS:
            problems.append(f"privacy.allowed_providers has an unknown provider: {name}")
    for role in ROLES:
        chain = cfg.get("roles", {}).get(role, {}).get("providers", [])
        if not chain:
            problems.append(f"roles.{role}.providers is empty")
        for name in chain:
            if name not in PROVIDERS:
                problems.append(f"roles.{role}.providers has an unknown provider: {name}")
        if chain and not any(name in allowed for name in chain):
            problems.append(f"roles.{role}: none of its providers is allowed for this project")
    tester = cfg.get("device", {}).get("tester", "user")
    if tester not in TESTERS:
        problems.append(f"device.tester must be one of {', '.join(TESTERS)}")
    minutes = cfg.get("device", {}).get("session_minutes", 30)
    if not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= 120:
        problems.append("device.session_minutes must be a whole number from 1 to 120")
    if cfg.get("react_native", {}).get("device_build", "release") not in ("release", "debug"):
        problems.append("react_native.device_build must be release or debug")
    for part in cfg.get("eval", {}).get("off") or []:
        if part not in ("planner", "qa", "checks", "skills", "code_map"):
            problems.append(f"eval.off has an unknown part: {part}")
    if not isinstance(cfg.get("map", {}).get("enabled", False), bool):
        problems.append("map.enabled must be true or false")
    budget_cfg = cfg.get("budget", {})
    if not isinstance(budget_cfg.get("enabled", False), bool):
        problems.append("budget.enabled must be true or false")
    eff_mode = cfg.get("efficiency", {}).get("mode", "balanced")
    if eff_mode not in EFFICIENCY_MODES:
        problems.append(f"efficiency.mode must be one of {', '.join(EFFICIENCY_MODES)}")
    for size in SIZES:
        value = budget_cfg.get(size)
        if value is not None and (
            not isinstance(value, int) or isinstance(value, bool) or value < 0
        ):
            problems.append(f"budget.{size} must be 0 (no limit) or a positive whole number")
    problems += architecture.problems(cfg)
    from .. import accounts, tickets  # late: they import the core, which imports this module
    from ..mcp import connections

    problems += accounts.problems(cfg)
    problems += connections.problems(cfg)
    problems += tickets.problems(cfg)
    from ..providers import models, profiles  # late: the providers package imports this module

    problems += models.problems(cfg)
    problems += profiles.problems(cfg)
    return problems


def warnings(cfg: dict[str, Any]) -> list[str]:
    """Things that are allowed but deserve attention."""
    notes: list[str] = []
    allowed = cfg.get("privacy", {}).get("allowed_providers", list(PROVIDERS))
    roles = cfg.get("roles", {})
    impl = [n for n in roles.get("implementer", {}).get("providers", []) if n in allowed]
    qa = [n for n in roles.get("qa", {}).get("providers", []) if n in allowed]
    if impl and qa and VENDOR.get(impl[0]) == VENDOR.get(qa[0]):
        notes.append(
            "The first QA provider has the same vendor as the first implementer. "
            "Reviews are stronger when the vendors differ."
        )
    return notes
