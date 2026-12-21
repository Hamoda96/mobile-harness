"""The guard policy: what an agent may read, edit and run.

Three answers: ALLOW, ASK (needs your one-time approval) and DENY (never through an
agent). The same policy serves every CLI; hook.py translates it to each protocol.
"""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from ..codemap import LOOKUPS as MAP_LOOKUPS
from ..config.schema import DEFAULT_GENERATED, DEFAULT_PROTECTED, DEFAULT_SECRETS
from ..core import device_session
from ..mcp.catalog import HARNESS
from ..paths import PROJECT_DIRNAME
from . import mcp_rules
from .commands import Segment, parse
from .globs import matches, normalize

# The tester changes no file: it only uses a device, in a device test you approved.
READ_ONLY_ROLES = frozenset({"planner", "qa", "tester"})
SUBAGENT_ROLES = frozenset({"planner", "implementer", "qa", "tester"})

# Files that configure the agents and their hooks. An agent that edits these could
# switch the guard off, so they are managed only by `mobile-harness rules sync`.
GUARD_FILES = (
    ".claude/settings.json",
    ".claude/settings.local.json",
    ".claude/hooks/**",
    ".codex/**",
    ".agents/hooks.json",
    ".agents/settings.json",
    ".gemini/**",
    ".mcp.json",
    ".agents/mcp_config.json",
    ".agents/skills/**",
    ".claude/skills/**",
    "skills-lock.json",
)

# Secrets that live outside the project, relative to the home folder.
HOME_SECRETS = (
    ".ssh/**",
    ".aws/**",
    ".gnupg/**",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".docker/config.json",
    ".kube/config",
    ".config/gh/**",
    ".config/gcloud/**",
    ".gradle/gradle.properties",
    ".claude/.credentials.json",
    ".codex/auth.json",
    ".gemini/oauth_creds.json",
    ".gemini/**/credentials*",
    ".mobile-harness/**",
    # The agent CLIs' own settings can hold MCP secrets in plain text.
    ".claude.json",
    ".codex/config.toml",
    ".gemini/config/mcp_config.json",
    "Library/Keychains/**",
    ".appstoreconnect/**",
    ".fastlane/**",
)

# Commands that change your repository's history or throw away work: never by an agent.
GIT_DENY = {
    "commit": "Agents never commit. The harness commits after you approve the change.",
    "rebase": "Rewriting history is yours to do.",
    "merge": "Merging is yours to do.",
    "pull": "Pulling merges into your branch; that is yours to do.",
    "reset": "Reset can throw away work.",
    "clean": "Clean deletes untracked files for good.",
    "stash": "Stash moves your uncommitted work away.",
    "checkout": "Checkout can switch branches or throw away changes.",
    "switch": "Switching branches is yours to do.",
    "restore": "Restore throws away changes. Ask for a rollback instead.",
    "tag": "Tags are yours to create.",
    "filter-branch": "Rewriting history is yours to do.",
    "filter-repo": "Rewriting history is yours to do.",
    "update-ref": "Changing refs directly is not allowed.",
    "cherry-pick": "Cherry-picking changes your branch; that is yours to do.",
    "revert": "Reverting creates commits; that is yours to do.",
    "am": "Applying mail patches creates commits.",
    "apply": "Use your edit tools, so every change goes through the guard.",
    "worktree": "Worktrees are managed by you.",
    "submodule": "Submodule changes are yours to do.",
}
GIT_READ = {
    "status",
    "diff",
    "log",
    "show",
    "blame",
    "ls-files",
    "ls-tree",
    "grep",
    "rev-parse",
    "describe",
    "shortlog",
    "cat-file",
    "fetch",
    "help",
    "version",
}
ASK_WORDS = (
    "deploy",
    "publish",
    "submit",
    "release",
    "upload",
    "promote",
    "rollout",
    "distribute",
)
WRITERS = {"sed", "perl", "tee", "cp", "mv", "rm", "truncate", "ln", "install", "dd", "rsync"}
DEVICE_TOOLS = {"maestro"}
# agent-device on the command line (the tester uses its MCP tools; these rules match them).
AGENT_DEVICE_COMMANDS = frozenset(
    {
        "action-button", "alert", "app-switcher", "apps", "appstate", "artifacts", "audio",
        "audit", "auth", "back", "batch", "boot", "capabilities", "cdp", "click", "clipboard",
        "close", "connect", "connection", "daemon", "debug", "device", "devices", "diff",
        "disconnect", "doctor", "events", "fill", "find", "focus", "fold", "gesture", "get",
        "hardware-button", "help", "home", "hover", "install", "install-from-source", "is",
        "keyboard", "lock-screen", "logs", "longpress", "mcp", "metro", "network", "open",
        "orientation", "perf", "plugins", "prepare", "press", "proxy", "push",
        "react-devtools", "react-native", "record", "reinstall", "replay", "screenshot",
        "scroll", "session", "settings", "shake", "shutdown", "snapshot", "swipe", "takeover",
        "telephony", "test", "trace", "trigger-app-event", "tv-remote", "type", "uninstall",
        "viewport", "wait", "web",
    }
)  # fmt: skip
AGENT_DEVICE_READ = frozenset({"help", "capabilities", "devices", "doctor"})
AGENT_DEVICE_READ_PAIRS = frozenset(
    {("device", "status"), ("daemon", "status"), ("session", "list")}
)
AGENT_DEVICE_OUTSIDE = frozenset(
    {"auth", "connect", "connection", "disconnect", "plugins", "proxy", "takeover", "artifacts"}
)
AGENT_DEVICE_ASK = {
    "uninstall": "It removes an app and its data from the device.",
    "reinstall": "It removes the app and its data, then installs it again.",
    "install-from-source": "It downloads app builds from the internet.",
    "replay": "It runs a whole saved script on the device.",
    "test": "It runs whole saved test scripts on the device.",
    "batch": "It runs several device commands at once.",
    "clear-app-state": "It deletes the app's data on the device.",
    "reset-keychain": "It wipes the simulator's keychain, for every app on it.",
}
# `mobile-harness map` actions that change the project's settings or install software.
MAP_ASK = {
    "on": "Turning on the code map changes the project's settings (it is built on this "
    "computer, from the code only).",
    "off": "Turning off the code map changes the project's settings.",
    "install": "Installing Graphify (the code map) installs software on this computer.",
}
# Graphify commands that only read its map; the others change its setup, write files, or
# can send files to an AI service.
GRAPHIFY_READ = frozenset({*MAP_LOOKUPS, "god-nodes", "cycles", "help"})
INSTALLERS = {"pipx": {"install", "reinstall", "upgrade", "inject", "uninstall"}}
INSTALLERS["brew"] = {"install", "reinstall", "upgrade", "uninstall", "tap"}
CLOUD_TOOLS = {"gcloud", "aws", "az", "kubectl", "terraform", "helm", "pulumi", "heroku", "vercel"}
SAFE_FASTLANE = {"lanes", "list", "--version", "-v", "env", "test", "tests", "lint", "scan"}
SAFE_NPX = {"expo", "react-native", "jest", "tsc", "eslint", "prettier", "detox", "pod-install"}


class Verdict(StrEnum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


@dataclass
class Decision:
    verdict: Verdict
    reason: str = ""
    approval_kind: str | None = None
    approval_action: str | None = None

    @property
    def allowed(self) -> bool:
        return self.verdict == Verdict.ALLOW


ALLOW = Decision(Verdict.ALLOW)


def _deny(reason: str) -> Decision:
    return Decision(Verdict.DENY, reason)


def _ask(reason: str, kind: str, action: str) -> Decision:
    return Decision(Verdict.ASK, reason, kind, action)


def _strongest(decisions: list[Decision]) -> Decision:
    for verdict in (Verdict.DENY, Verdict.ASK):
        for decision in decisions:
            if decision.verdict == verdict:
                return decision
    return ALLOW


# Harness commands that only the user may decide, so the guard asks them first.
RULE_CHANGES = {("config", "set"), ("rules", "add"), ("lessons", "add"), ("lessons", "keep")}
HARNESS_ASK = {
    "push": "Pushing needs your approval.",
    "close": "Committing needs your approval.",
    "rollback": "Rolling back undoes the agents' changes. It needs your approval.",
    "waive": "Accepting a failed check or review needs your approval.",
    "budget": "Raising the token budget needs your approval.",
    "device-test": "An agent will use your device or simulator (taps, screenshots, installs).",
}


class Policy:
    def __init__(
        self,
        root: Path,
        cfg: dict[str, Any] | None = None,
        role: str = "lead",
        task: str | None = None,
    ) -> None:
        cfg = cfg or {}
        paths = cfg.get("paths", {})
        self.root = root.resolve()
        self.role = role
        self.task = task  # the task a team agent works on (MOBILE_HARNESS_TASK)
        self.secrets = list(paths.get("secrets", DEFAULT_SECRETS))
        self.protected = list(paths.get("protected", DEFAULT_PROTECTED))
        self.generated = list(paths.get("generated", DEFAULT_GENERATED))
        self.home = Path.home().resolve()
        self.temp = Path(tempfile.gettempdir()).resolve()
        connections = cfg.get("connections", {})
        self.connections = list(connections) if isinstance(connections, dict) else []
        ticket_cfg = cfg.get("tickets", {})
        server = ticket_cfg.get("server") if isinstance(ticket_cfg, dict) else ""
        if isinstance(server, str) and server:
            # Changes to tickets ask, whoever added the server. Claude Code writes a name
            # like "my.tracker" as "my_tracker" in its tool names.
            self.connections += [server, re.sub(r"[^A-Za-z0-9_-]", "_", server)]

    # ---- paths -------------------------------------------------------------------------

    def _absolute(self, path: str) -> Path:
        expanded = os.path.expanduser(normalize(path))
        candidate = Path(expanded)
        if not candidate.is_absolute():
            candidate = self.root / candidate
        try:
            return candidate.resolve()
        except OSError:
            return candidate

    def relative(self, path: str) -> str | None:
        """Path relative to the project with forward slashes, or None if outside it."""
        absolute = self._absolute(path)
        try:
            return absolute.relative_to(self.root).as_posix()
        except ValueError:
            return None

    def _home_secret(self, path: str) -> str | None:
        absolute = self._absolute(path)
        try:
            rel = absolute.relative_to(self.home).as_posix()
        except ValueError:
            return None
        return matches(rel, HOME_SECRETS)

    def _in_temp(self, path: str) -> bool:
        absolute = self._absolute(path)
        return absolute == self.temp or self.temp in absolute.parents

    def check_read(self, path: str) -> Decision:
        rel = self.relative(path)
        if rel is None:
            if (rule := self._home_secret(path)) is not None:
                return _deny(f"{path} holds credentials ({rule}). Agents never read secrets.")
            if re.match(r"^/proc/[^/]+/environ$", normalize(path)):
                return _deny(f"{path} shows a program's secrets. Agents never read secrets.")
            return ALLOW
        if (rule := matches(rel, self.secrets)) is not None:
            return _deny(f"{rel} is a secret file ({rule}). Agents never read secrets.")
        if (
            self.role in SUBAGENT_ROLES
            and rel.startswith(f"{PROJECT_DIRNAME}/")
            and not rel.startswith(f"{PROJECT_DIRNAME}/runs/")
        ):
            return _deny("The harness folder is private to the harness.")
        return ALLOW

    def check_edit(self, path: str) -> Decision:
        rel = self.relative(path)
        if rel is None:
            if self._in_temp(path):
                return ALLOW
            return _deny(f"{path} is outside the project. Agents only change project files.")
        if (rule := matches(rel, self.secrets)) is not None:
            return _deny(f"{rel} is a secret file ({rule}). Agents never touch secrets.")
        if rel == ".git" or rel.startswith(".git/"):
            return _deny("Git's own files are never edited by agents.")
        if rel == PROJECT_DIRNAME or rel.startswith(f"{PROJECT_DIRNAME}/"):
            return _deny("The harness folder is managed by the harness only.")
        if (rule := matches(rel, GUARD_FILES)) is not None:
            return _deny(f"{rel} configures the agents and their guard ({rule}).")
        if self.role in READ_ONLY_ROLES:
            return _deny(f"The {self.role} role is read-only.")
        if (rule := matches(rel, self.generated)) is not None:
            return _deny(f"{rel} is generated ({rule}). Change the source it is built from.")
        if rel.endswith(".pbxproj"):
            return _deny(
                "Xcode project files are not edited by hand. Use the Xcode build tools, "
                "or ask the user to add the file in Xcode."
            )
        if (rule := matches(rel, self.protected)) is not None:
            return _ask(f"{rel} is a protected file ({rule}).", "edit", rel)
        return ALLOW

    # ---- commands ----------------------------------------------------------------------

    def check_command(self, command: str) -> Decision:
        parsed = parse(command)
        decisions: list[Decision] = []
        for word in parsed.all_words:
            for candidate in (word, word.split("=", 1)[-1]):
                if not candidate or candidate.startswith("-") or "\n" in candidate:
                    continue
                read = self.check_read(candidate)
                if read.verdict == Verdict.DENY and "never read secrets" in read.reason:
                    return _deny(f"The command touches a secret: {read.reason}")
        for target in parsed.redirect_targets:
            decisions.append(self.check_edit(target))
        programs = [segment.program for segment in parsed.segments]
        if any(p in ("curl", "wget") for p in programs) and any(
            p in ("sh", "bash", "zsh", "python", "python3", "node") for p in programs[1:]
        ):
            return _deny("Piping a download into an interpreter is not allowed.")
        for segment in parsed.segments:
            decisions.append(self._segment(segment, command))
            decisions.extend(self._writes_to_paths(segment))
        decision = _strongest(decisions)
        if decision.verdict == Verdict.ASK:
            # Bind the approval to the whole command, not only the risky part.
            decision.approval_kind, decision.approval_action = "command", command
        return decision

    def _writes_to_paths(self, segment: Segment) -> list[Decision]:
        if segment.program not in WRITERS:
            return []
        if segment.program in ("sed", "perl") and not any(a.startswith("-i") for a in segment.args):
            return []
        return [
            self.check_edit(arg)
            for arg in segment.args
            if not arg.startswith("-") and ("/" in arg or "." in arg)
        ]

    def _segment(self, segment: Segment, raw: str) -> Decision:
        program, args = segment.program, segment.args
        lowered = [arg.lower() for arg in args]
        if not program:
            return ALLOW
        if program in ("sudo", "doas", "su") or "sudo" in segment.wrappers:
            return _deny("Agents never run commands as an administrator.")
        if program in ("mkfs", "diskutil", "fdisk", "format"):
            return _deny("Disk tools are never run by agents.")
        if program == "security" and any(
            a in ("find-generic-password", "find-internet-password", "dump-keychain")
            for a in lowered
        ):
            return _deny("Reading the keychain is never allowed.")
        if program == "secret-tool" and lowered[:1] in (["lookup"], ["search"]):
            return _deny("Reading the keyring is never allowed.")
        if program.startswith("git-credential"):
            return _deny("Credential helpers print passwords. Agents never run them.")
        if program in ("env", "printenv", "set", "export") and not args:
            return _deny("Printing the whole environment can leak secrets.")
        bsd_env = bool(args) and re.fullmatch(r"[A-Za-z]*e[A-Za-z]*", args[0]) is not None
        if program == "ps" and (
            bsd_env or any(re.fullmatch(r"-[A-Za-z]*E[A-Za-z]*", a) for a in args)
        ):
            return _deny("Showing other programs' environment can leak secrets.")
        if program in ("mobile-harness", "mh", "harness") or (
            program.startswith("python") and "mobile_harness" in args
        ):
            return self._harness(args)
        if program == "git":
            return self._git(args)
        if program == "gh":
            return self._gh(args, raw)
        if program == "rm":
            return self._rm(args)
        if program in ("curl", "wget") and any(
            a in ("-x", "--request", "-d", "--data", "--data-binary", "-f", "--form", "-t")
            or a.startswith(("--data", "--upload-file", "-xpost", "-xput", "-xdelete"))
            for a in lowered
        ):
            return _ask("This command sends data to a server.", "command", raw)
        if program == "fastlane" or (program == "bundle" and "fastlane" in lowered):
            # Lanes are named by you, so only well-known local lanes run without asking.
            words = [a for a in lowered if a not in ("exec", "fastlane", "android", "ios")]
            if not words or words[0] not in SAFE_FASTLANE:
                return _ask("Fastlane lanes can sign, upload or publish.", "command", raw)
        if program == "eas" and args and lowered[0] in ("build", "submit", "update"):
            return _ask(f"`eas {args[0]}` costs money or publishes to users.", "command", raw)
        if program == "firebase" and any(
            a.startswith(("deploy", "remoteconfig", "appdistribution", "auth:import"))
            or a.endswith(":delete")
            for a in lowered
        ):
            return _ask("This Firebase command changes a live project.", "command", raw)
        if program in CLOUD_TOOLS:
            return _ask(f"`{program}` changes cloud infrastructure.", "command", raw)
        if program == "xcrun" and any(a in ("altool", "notarytool") for a in lowered):
            return _ask("This uploads to Apple.", "command", raw)
        if program == "asc" and any(
            w in a for a in lowered for w in (*ASK_WORDS, "create", "delete")
        ):
            return _ask("This changes App Store Connect.", "command", raw)
        if program in ("gradlew", "gradle", "gradlew.bat") and any(
            word in arg for arg in lowered for word in ("publish", "upload", "promote")
        ):
            return _ask("This Gradle task publishes outside your machine.", "command", raw)
        if program in ("npm", "yarn", "pnpm", "bun") and args:
            return self._package_manager(program, lowered, raw)
        if program in INSTALLERS and lowered[:1] and lowered[0] in INSTALLERS[program]:
            return _ask("Installing software on this computer needs your approval.", "command", raw)
        if program == "graphify":
            return self._graphify(lowered, raw)
        python_add = program in ("pip", "pip3", "uv", "poetry") and any(
            a in ("install", "add") for a in lowered
        )
        if python_add and len([a for a in lowered if not a.startswith("-")]) > 1:
            return _ask("Adding a dependency needs your approval.", "command", raw)
        if program in ("flutter", "dart") and "pub" in lowered and "add" in lowered:
            return _ask("Adding a dependency needs your approval.", "command", raw)
        if program == "npx" and args and lowered[0].split("@")[0] not in SAFE_NPX:
            return _ask(f"`npx {args[0]}` downloads and runs a package.", "command", raw)
        if program == "adb" and args and not set(lowered[:1]) & {"devices", "logcat", "version"}:
            return _ask("Agents use devices only when you ask.", "command", raw)
        if (
            program == "xcrun"
            and "simctl" in lowered
            and any(a in ("install", "launch", "erase", "boot", "uninstall") for a in lowered)
        ):
            return _ask("Agents use simulators only when you ask.", "command", raw)
        if program == "agent-device":
            return self._agent_device(lowered, raw)
        if program in DEVICE_TOOLS:
            return _ask("Agents use devices only when you ask.", "command", raw)
        if program == "android" and lowered[:1] == ["skills"] and lowered[1:2] != ["list"]:
            return _ask("Installing agent skills needs your approval.", "command", raw)
        if (
            program in ("claude", "codex", "agy", "gemini")
            and lowered[:1] in (["plugin"], ["plugins"], ["mcp"], ["extensions"])
            and set(lowered[1:3]) & {"add", "install", "remove", "uninstall", "enable", "update"}
        ):
            return _ask(
                "Changing an agent CLI's plugins or tools needs your approval.", "command", raw
            )
        return ALLOW

    def _agent_device(self, args: list[str], raw: str) -> Decision:
        words = [a for a in args if not a.startswith("-")]
        commands = [w for w in words if w in AGENT_DEVICE_COMMANDS]
        if "mcp" in commands:
            return _deny("Only the agent CLIs start MCP servers.")
        if outside := [w for w in commands if w in AGENT_DEVICE_OUTSIDE]:
            return _ask(
                f"`agent-device {outside[0]}` reaches a device cloud or another computer.",
                "command",
                raw,
            )
        for word in words:
            if word in AGENT_DEVICE_ASK:
                return _ask(AGENT_DEVICE_ASK[word], "command", raw)
        only_reads = all(c in AGENT_DEVICE_READ for c in commands)
        read_pair = tuple(words[:2]) in AGENT_DEVICE_READ_PAIRS and not [
            w for w in words[2:] if w in AGENT_DEVICE_COMMANDS
        ]
        releasing = ("device", "release") in zip(words, words[1:], strict=False)
        if (only_reads or read_pair) and not releasing:
            return ALLOW
        # A device test goes through agent-device's MCP tools, whose arguments the guard
        # can check; on the command line every device command asks.
        return _ask("Agents use devices only when you ask.", "command", raw)

    def _graphify(self, args: list[str], raw: str) -> Decision:
        words = [a for a in args if not a.startswith("-")]
        if not words or words[0] in GRAPHIFY_READ:
            return ALLOW
        return _ask(
            f"`graphify {words[0]}` changes Graphify's setup, writes files or can send files "
            "to an AI service. The harness keeps the code map up to date "
            "(`mobile-harness map update`).",
            "command",
            raw,
        )

    def _harness(self, args: list[str]) -> Decision:
        words = [a for a in args if not a.startswith("-") and a not in ("-m", "mobile_harness")]
        sub = words[0] if words else ""
        action = words[1] if len(words) > 1 else ""
        if sub == "map" and (action in ("", "show") or action in MAP_LOOKUPS):
            return ALLOW  # lookups only read the code map
        if self.role in SUBAGENT_ROLES:
            return _deny("Team agents do not run mobile-harness; the Lead does.")
        if sub == "git-credential":
            return _deny("The credential helper prints a token. Only git runs it.")
        if sub == "mcp" and action in ("run", "serve"):
            return _deny("Only the agent CLIs start MCP servers.")
        if sub in ("test-accounts", "test-account") and action == "add":
            return _deny(
                f"`mobile-harness {sub} add` is for the user, in their own terminal: the "
                "password is typed there."
            )
        if sub == "connections" and action in ("import", "add", "remove", "secret"):
            return _deny(
                f"`mobile-harness connections {action}` is for the user, in their own "
                "terminal: secrets are typed there."
            )
        if (
            sub in ("approve", "guard", "uninstall", "setup", "ui")
            or (sub == "rules" and "remove" in words)
            or (sub == "coexist" and action in ("pause", "resume"))
        ):
            return _deny(f"`mobile-harness {sub}` is for the user, in their own terminal.")
        raw = " ".join(["mobile-harness", *args])
        if "--on-my-responsibility" in args:
            return _ask("This overrides a project rule on your responsibility.", "command", raw)
        if sub == "task" and action == "model" and "--user-choice" in args:
            return _ask(
                "Using a model outside your allowed list needs your approval.", "command", raw
            )
        if sub == "task" and action in HARNESS_ASK:
            needs = action != "close" or any(a in ("--commit", "-m", "--message") for a in args)
            needs = needs and not (action == "rollback" and "--dry-run" in args)
            needs = needs and not (action == "device-test" and "--stop" in args)
            if needs:
                return _ask(HARNESS_ASK[action], "command", raw)
        if sub == "skills" and action in ("add", "update", "remove"):
            return _ask("Installing or removing agent skills needs your approval.", "command", raw)
        if sub == "map" and action in MAP_ASK:
            return _ask(MAP_ASK[action], "command", raw)
        if sub == "lsp" and action in ("add", "remove"):
            return _ask("Changing Claude Code's plugins needs your approval.", "command", raw)
        if sub == "account" and action in ("add", "remove", "use"):
            return _ask(
                "Changing GitHub accounts or a repository's identity needs your approval.",
                "command",
                raw,
            )
        if sub == "profiles" and action in ("add", "remove", "use"):
            return _ask(
                "Changing AI CLI profiles or which account a project uses needs your approval.",
                "command",
                raw,
            )
        if sub in ("claude", "codex", "agy") and (action or "--global" in args):
            return _ask(
                "Changing AI CLI profiles or which account a project uses needs your approval.",
                "command",
                raw,
            )
        if sub == "connect" and (len(words) >= 3 or "--global" in args):
            return _ask(
                "Changing connections or accounts needs your approval.",
                "command",
                raw,
            )
        known_subs = {
            "",
            "setup",
            "doctor",
            "detect",
            "scan",
            "architecture",
            "arch",
            "models",
            "skills",
            "mcp",
            "account",
            "profiles",
            "providers",
            "claude",
            "codex",
            "agy",
            "connect",
            "ui",
            "connections",
            "tickets",
            "board",
            "test-accounts",
            "test-account",
            "flows",
            "metrics",
            "scenarios",
            "problems",
            "lessons",
            "eval",
            "map",
            "lsp",
            "check",
            "task",
            "approve",
            "guard",
            "rules",
            "config",
            "debug",
            "coexist",
            "uninstall",
            "git-credential",
        }
        if sub not in known_subs and (action or "--global" in args):
            return _ask(
                "Changing connections or accounts needs your approval.",
                "command",
                raw,
            )
        if sub == "mcp" and action in ("add", "remove"):
            return _ask(
                "Adding or removing the agents' MCP servers needs your approval.", "command", raw
            )
        if sub in ("test-accounts", "test-account") and action == "remove":
            return _ask("Removing a test account needs your approval.", "command", raw)
        if sub == "tickets" and action in ("set", "style"):
            return _ask(
                "Changing where tickets are read or how they are written needs your approval.",
                "command",
                raw,
            )
        if (sub, action) in RULE_CHANGES:
            return _ask(
                "Changing the project's settings or rules needs your approval.", "command", raw
            )
        return ALLOW

    def _git(self, args: list[str]) -> Decision:
        rest = list(args)
        while rest and rest[0].startswith("-"):
            flag = rest.pop(0)
            if flag in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") and rest:
                rest.pop(0)
        if not rest:
            return ALLOW
        sub, sub_args = rest[0], rest[1:]
        if sub == "credential" or sub.startswith("credential-"):
            return _deny("Git credential commands print passwords. Agents never run them.")
        if sub == "push":
            if any(a in ("-f", "--force", "--mirror", "--delete", "-d") for a in sub_args) or any(
                a.startswith(("--force", "+")) for a in sub_args
            ):
                return _deny("Force pushes and remote deletes are never done by agents.")
            return _ask("Pushing needs your approval.", "command", "git " + " ".join(args))
        if sub in GIT_DENY:
            return _deny(GIT_DENY[sub])
        if sub == "branch" and any(
            a in ("-d", "-D", "--delete", "-m", "-M", "--move", "-f", "--force") for a in sub_args
        ):
            return _deny("Deleting or renaming branches is yours to do.")
        if sub == "remote" and sub_args and sub_args[0] not in ("-v", "show", "get-url"):
            return _deny("Changing remotes is yours to do.")
        if sub == "config" and not any(
            a in ("--get", "--list", "-l", "--get-all") for a in sub_args
        ):
            return _deny("Changing git config is yours to do.")
        if sub in GIT_READ or sub in ("branch", "remote", "config", "add", "rm", "mv"):
            return ALLOW
        return ALLOW

    def _gh(self, args: list[str], raw: str) -> Decision:
        lowered = [a.lower() for a in args]
        if not lowered:
            return ALLOW
        if lowered[0] == "auth" and "token" in lowered:
            return _deny("Printing tokens is never allowed.")
        reading = (
            lowered[0] in ("pr", "issue", "run", "repo", "release")
            and len(lowered) > 1
            and (lowered[1] in ("view", "list", "diff", "checks", "status"))
        )
        if reading:
            return ALLOW
        if lowered[0] == "api":
            method = "GET"
            for index, arg in enumerate(lowered):
                if arg in ("-x", "--method") and index + 1 < len(lowered):
                    method = lowered[index + 1].upper()
                elif arg.startswith("--method="):
                    method = arg.split("=", 1)[1].upper()
            has_fields = any(a in ("-f", "-F", "--field", "--raw-field", "--input") for a in args)
            if method == "GET" and not has_fields:
                return ALLOW
        return _ask("This changes something on GitHub.", "command", raw)

    def _rm(self, args: list[str]) -> Decision:
        targets = [a for a in args if not a.startswith("-")]
        for target in targets:
            absolute = self._absolute(target)
            if absolute in (self.root, self.home, Path(absolute.anchor)) or target in ("*", "~"):
                return _deny("Deleting the project, your home or the disk is never allowed.")
            if self.relative(target) is None and not self._in_temp(target):
                return _deny(f"{target} is outside the project.")
            decision = self.check_edit(target)
            if not decision.allowed:
                return decision
        return ALLOW

    def _package_manager(self, program: str, lowered: list[str], raw: str) -> Decision:
        sub = lowered[0]
        if sub == "publish" or (sub == "npm" and "publish" in lowered):
            return _ask("Publishing a package needs your approval.", "command", raw)
        adding = sub in ("add",) or (
            sub in ("install", "i") and any(not a.startswith("-") for a in lowered[1:])
        )
        if adding:
            return _ask("Adding a dependency needs your approval.", "command", raw)
        if sub in ("exec", "dlx", "x") and program in ("pnpm", "yarn", "bun"):
            return _ask(f"`{program} {sub}` downloads and runs a package.", "command", raw)
        return ALLOW

    # ---- MCP tools ---------------------------------------------------------------------

    def check_mcp(self, tool_name: str, arguments: dict[str, Any] | None = None) -> Decision:
        tool = mcp_rules.parse(tool_name, self.connections)
        # A device test you approved covers its tester: its taps do not ask one by one.
        session = device_session.for_agent(self.root, self.role, self.task)
        evidence = session.evidence if session is not None else None
        risky = mcp_rules.risky_arguments(tool, arguments or {}, evidence)
        granted = tool.device and not risky and session is not None
        if tool.known is not None and tool.known.name == HARNESS.name and not granted:
            return _deny(f"{tool_name}: only the device tester uses it, while its test runs.")
        if self.role in READ_ONLY_ROLES and not tool.read and not granted:
            if session is not None and risky:
                return _deny(f"{tool_name}: {risky} A device test cannot ask you, so no.")
            if self.role == device_session.ROLE and tool.device:
                return _deny(f"{tool_name}: the device test is over, or it never started.")
            return _deny(f"The {self.role} role is read-only, and {tool_name} may change things.")
        if risky:
            return _ask(f"{tool_name}: {risky}", "mcp", tool_name)
        if granted:
            return ALLOW
        if tool.device:
            return _ask(
                f"{tool_name}: agents use devices and simulators only when you ask.",
                "mcp",
                tool_name,
            )
        if reason := tool.ask_reason:
            return _ask(f"{tool_name}: {reason}", "mcp", tool_name)
        return ALLOW
