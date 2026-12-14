"""Agent CLI accounts and profiles: saved globally, chosen per project.

Just like GitHub accounts, you can keep multiple Claude Code (`CLAUDE_CONFIG_DIR`),
Codex (`CODEX_HOME`) or Antigravity (`agy`) profiles in global config and pick which
one each project uses.

mobile-harness stores no tokens and never reads CLI credential files: it only runs each
CLI's own status command (`claude auth status`, `codex login status`, `agy login --status`).
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import proc
from ..config.schema import PROVIDERS

ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
ENV_VAR: dict[str, str] = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME"}
DEFAULT_DIR: dict[str, str] = {"claude": "~/.claude", "codex": "~/.codex"}
PROFILE_PARENTS: dict[str, str] = {"claude": ".claude-profiles", "codex": ".codex-profiles"}
AUTH_TIMEOUT_S = 15

_AGY_SIGNED_IN = re.compile(
    r"signed\s+in\s+as\s+([^\s()]+)(?:\s*\(([^)]+)\))?",
    re.IGNORECASE,
)
_CODEX_LOGGED_IN = re.compile(r"logged\s+in(?:\s+using\s+(.+))?", re.IGNORECASE)


@dataclass(frozen=True)
class Profile:
    provider: str  # claude | codex | agy
    id: str  # user's short name: personal, work, default...
    dir: str = ""  # CLAUDE_CONFIG_DIR or CODEX_HOME ("" = CLI default)
    email: str = ""  # confirmed/expected account email (or display label)

    @property
    def supports_dir(self) -> bool:
        return self.provider in ENV_VAR

    @property
    def dir_path(self) -> Path | None:
        return Path(self.dir).expanduser() if self.dir else None

    def env(self) -> dict[str, str]:
        var = ENV_VAR.get(self.provider)
        if var and self.dir:
            return {var: str(Path(self.dir).expanduser())}
        return {}

    def to_cfg(self) -> dict[str, str]:
        data: dict[str, str] = {}
        if self.dir:
            data["dir"] = self.dir
        if self.email:
            data["email"] = self.email
        return data

    def label(self) -> str:
        bits: list[str] = []
        if self.email:
            bits.append(self.email)
        if self.dir:
            bits.append(self.dir)
        elif self.provider in DEFAULT_DIR:
            bits.append(f"default {DEFAULT_DIR[self.provider]}")
        return f"{self.id} ({', '.join(bits)})" if bits else self.id


@dataclass(frozen=True)
class AuthStatus:
    provider: str
    logged_in: bool | None  # True, False, or None when unknown / not installed
    email: str = ""
    method: str = ""
    detail: str = ""
    config_dir: str = ""

    def summary(self) -> str:
        if self.logged_in is True:
            who = f"as {self.email}" if self.email else ""
            how = f" ({self.method})" if self.method else ""
            if who:
                return f"signed in {who}{how}"
            return f"signed in{how}"
        if self.logged_in is False:
            return "not signed in"
        return f"status unknown ({self.detail})" if self.detail else "status unknown"


@dataclass(frozen=True)
class Discovered:
    provider: str
    suggested_id: str
    dir: str
    status: AuthStatus


# ---- config loading & validation ---------------------------------------------------------


def load_all(cfg: dict[str, Any]) -> dict[str, dict[str, Profile]]:
    """All configured profiles, grouped by provider."""
    raw = cfg.get("provider_profiles") or {}
    out: dict[str, dict[str, Profile]] = {provider: {} for provider in PROVIDERS}
    if not isinstance(raw, dict):
        return out
    for provider, table in raw.items():
        if provider not in out or not isinstance(table, dict):
            continue
        for pid, entry in table.items():
            if not isinstance(entry, dict):
                continue
            out[provider][str(pid)] = Profile(
                provider=provider,
                id=str(pid),
                dir=str(entry.get("dir", "") or "").strip(),
                email=str(entry.get("email", "") or "").strip(),
            )
    return out


def for_provider(cfg: dict[str, Any], provider: str) -> dict[str, Profile]:
    return load_all(cfg).get(provider, {})


def selected_id(cfg: dict[str, Any], provider: str) -> str:
    section = cfg.get("providers") or {}
    if not isinstance(section, dict):
        return ""
    return str(section.get(provider, "") or "").strip()


def selected(cfg: dict[str, Any], provider: str) -> Profile | None:
    pid = selected_id(cfg, provider)
    if not pid:
        return None
    return for_provider(cfg, provider).get(pid)


def env_for(cfg: dict[str, Any], provider: str) -> dict[str, str]:
    profile = selected(cfg, provider)
    return profile.env() if profile is not None else {}


def profile_dirs(cfg: dict[str, Any], provider: str) -> list[tuple[str, Path]]:
    """Every custom config directory configured for `provider`: [(profile_id, path), ...]."""
    out: list[tuple[str, Path]] = []
    seen: set[Path] = set()
    for profile in for_provider(cfg, provider).values():
        path = profile.dir_path
        if path is not None and profile.supports_dir:
            resolved = path.resolve()
            if resolved not in seen:
                seen.add(resolved)
                out.append((profile.id, path))
    return out


def problems(cfg: dict[str, Any]) -> list[str]:
    """Config problems, for `config.validate`."""
    found: list[str] = []
    raw_profiles = cfg.get("provider_profiles")
    if raw_profiles is not None and not isinstance(raw_profiles, dict):
        found.append("provider_profiles must be a table: [provider_profiles.<provider>.<id>]")
    elif isinstance(raw_profiles, dict):
        for provider, table in raw_profiles.items():
            if provider not in PROVIDERS:
                found.append(f"provider_profiles.{provider}: unknown provider")
                continue
            if not isinstance(table, dict):
                found.append(f"provider_profiles.{provider} must be a table of profiles")
                continue
            for pid, entry in table.items():
                if not ID.match(str(pid)):
                    found.append(
                        f"provider_profiles.{provider}.{pid}: use lowercase letters, digits, - or _"
                    )
                if not isinstance(entry, dict):
                    found.append(f"provider_profiles.{provider}.{pid} must be a table")
                    continue
                dir_val = str(entry.get("dir", "") or "").strip()
                email_val = str(entry.get("email", "") or "").strip()
                if dir_val and provider not in ENV_VAR:
                    found.append(
                        f"provider_profiles.{provider}.{pid}.dir is not supported: {provider} "
                        "uses one active sign-in (set email instead)"
                    )
                if email_val and "@" not in email_val:
                    found.append(
                        f"provider_profiles.{provider}.{pid}.email is not an email address"
                    )

    loaded = load_all(cfg)
    raw_selected = cfg.get("providers")
    if raw_selected is not None and not isinstance(raw_selected, dict):
        found.append("providers must be a table: providers.<provider> = '<profile>'")
    elif isinstance(raw_selected, dict):
        for provider, pid in raw_selected.items():
            if provider not in PROVIDERS:
                found.append(f"providers.{provider}: unknown provider")
                continue
            if not isinstance(pid, str):
                found.append(f"providers.{provider} must be a profile name")
                continue
            if pid.strip() and pid.strip() not in loaded.get(provider, {}):
                found.append(
                    f"providers.{provider} is {pid.strip()}, which is not in "
                    f"[provider_profiles.{provider}]"
                )
    return found


# ---- CLI auth probing & discovery -------------------------------------------------------


def login_hint(provider: str, profile_dir: str = "", *, switch: bool = False) -> str:
    """Exact shell command for the user to sign in (or switch accounts) for this profile."""
    if provider == "agy":
        return "agy logout && agy login" if switch else "agy login"
    cmd = "claude auth login" if provider == "claude" else "codex login"
    var = ENV_VAR.get(provider)
    if var and profile_dir:
        return f"{var}={profile_dir} {cmd}"
    return cmd


def parse_claude_auth(
    stdout: str, stderr: str = "", returncode: int = 0, config_dir: str = ""
) -> AuthStatus:
    text = (stdout or "").strip()
    try:
        data = json.loads(text)
    except ValueError:
        combined = f"{stdout}\n{stderr}".strip()
        lower = combined.lower()
        if any(tok in lower for tok in ("not logged in", "not signed in", "please run /login")):
            return AuthStatus("claude", False, detail=combined[:120], config_dir=config_dir)
        return AuthStatus("claude", None, detail=combined[:120], config_dir=config_dir)
    if not isinstance(data, dict):
        return AuthStatus("claude", None, detail="unexpected auth status", config_dir=config_dir)
    logged_in = data.get("loggedIn")
    if not isinstance(logged_in, bool):
        logged_in = None
    email = str(data.get("email") or data.get("accountEmail") or "").strip()
    method = str(data.get("authMethod") or "").strip()
    if method == "none":
        method = ""
    sub = str(data.get("subscriptionType") or "").strip()
    if sub and sub not in method:
        method = f"{method}, {sub}" if method else sub
    resolved_dir = str(data.get("configDirectory") or config_dir or "")
    return AuthStatus("claude", logged_in, email=email, method=method, config_dir=resolved_dir)


def parse_codex_auth(
    stdout: str, stderr: str = "", returncode: int = 0, config_dir: str = ""
) -> AuthStatus:
    combined = "\n".join(
        line.strip()
        for line in f"{stdout}\n{stderr}".splitlines()
        if line.strip() and not line.strip().startswith("WARNING:")
    )
    lower = combined.lower()
    if "not logged in" in lower or "logged out" in lower:
        return AuthStatus("codex", False, detail=combined[:120], config_dir=config_dir)
    if match := _CODEX_LOGGED_IN.search(combined):
        method = (match.group(1) or "").strip().rstrip(".")
        return AuthStatus(
            "codex", True, method=method, detail=combined[:120], config_dir=config_dir
        )
    if "operation not permitted" in lower or "permission denied" in lower:
        return AuthStatus("codex", None, detail=combined[:120], config_dir=config_dir)
    if returncode != 0:
        return AuthStatus("codex", False, detail=combined[:120], config_dir=config_dir)
    return AuthStatus("codex", None, detail=combined[:120], config_dir=config_dir)


def parse_agy_auth(
    stdout: str, stderr: str = "", returncode: int = 0, config_dir: str = ""
) -> AuthStatus:
    combined = f"{stdout}\n{stderr}".strip()
    lower = combined.lower()
    if "operation not permitted" in lower or "permission denied" in lower:
        return AuthStatus("agy", None, detail=combined[:120], config_dir=config_dir)
    if "not signed in" in lower or "not logged in" in lower:
        return AuthStatus("agy", False, detail=combined[:120], config_dir=config_dir)
    if match := _AGY_SIGNED_IN.search(combined):
        email = match.group(1).strip().rstrip(".")
        method = (match.group(2) or "").strip()
        return AuthStatus("agy", True, email=email, method=method, config_dir=config_dir)
    if returncode == 0 and combined:
        return AuthStatus("agy", True, detail=combined[:120], config_dir=config_dir)
    if returncode != 0:
        return AuthStatus("agy", False, detail=combined[:120], config_dir=config_dir)
    return AuthStatus("agy", None, detail=combined[:120], config_dir=config_dir)


def auth_status(provider: str, profile_dir: str = "", *, exe: str | None = None) -> AuthStatus:
    """Check whether `provider` (for `profile_dir`, if any) is signed in via its CLI."""
    binary = exe or shutil.which(provider)
    if binary is None:
        return AuthStatus(provider, None, detail="not installed", config_dir=profile_dir)
    env: dict[str, str] = {"NO_COLOR": "1"}
    var = ENV_VAR.get(provider)
    if var and profile_dir:
        env[var] = str(Path(profile_dir).expanduser())
    argv_map = {
        "claude": [binary, "auth", "status"],
        "codex": [binary, "login", "status"],
        "agy": [binary, "login", "--status"],
    }
    argv = argv_map.get(provider)
    if argv is None:
        return AuthStatus(provider, None, detail="unknown provider", config_dir=profile_dir)
    result = proc.run(argv, timeout=AUTH_TIMEOUT_S, env=env)
    if result.timed_out:
        return AuthStatus(provider, None, detail="timed out", config_dir=profile_dir)
    if provider == "claude":
        return parse_claude_auth(result.stdout, result.stderr, result.returncode, profile_dir)
    if provider == "codex":
        return parse_codex_auth(result.stdout, result.stderr, result.returncode, profile_dir)
    return parse_agy_auth(result.stdout, result.stderr, result.returncode, profile_dir)


def sanitize_id(name: str, fallback: str = "default") -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", name.strip().lower()).strip("-_")[:32]
    return cleaned if cleaned and ID.match(cleaned) else fallback


def discover(providers: list[str] | tuple[str, ...], home: Path | None = None) -> list[Discovered]:
    """Find the default CLI login and any existing profile folders for each installed provider."""
    base = home or Path.home()
    found: list[Discovered] = []
    for provider in providers:
        exe = shutil.which(provider)
        if exe is None:
            continue
        default_status = auth_status(provider, "", exe=exe)
        found.append(Discovered(provider, "default", "", default_status))
        parent_name = PROFILE_PARENTS.get(provider)
        if not parent_name:
            continue
        parent = base / parent_name
        if not parent.is_dir():
            continue
        try:
            children = sorted(
                p for p in parent.iterdir() if p.is_dir() and not p.name.startswith(".")
            )
        except OSError:
            continue
        for child in children:
            rel_dir = f"~/{parent_name}/{child.name}"
            status = auth_status(provider, rel_dir, exe=exe)
            found.append(Discovered(provider, sanitize_id(child.name, "profile"), rel_dir, status))
    return found


# ---- doctor lines -----------------------------------------------------------------------


def global_lines(
    cfg: dict[str, Any], provider: str, *, exe: str | None = None
) -> list[tuple[bool | None, str, str]]:
    """Machine-level auth & profile checks for one installed provider."""
    from ..rules import generator

    configured = for_provider(cfg, provider)
    if not configured:
        status = auth_status(provider, "", exe=exe)
        if status.logged_in is True:
            return [(True, f"{provider} auth: {status.summary()}", "")]
        if status.logged_in is False:
            return [(False, f"{provider} auth: not signed in", f"Run: {login_hint(provider)}")]
        return [(None, f"{provider} auth: {status.summary()}", "")]

    lines: list[tuple[bool | None, str, str]] = []
    default_id = selected_id(cfg, provider)
    for profile in configured.values():
        tag = " [default]" if profile.id == default_id else ""
        status = auth_status(provider, profile.dir, exe=exe)
        where = profile.dir or DEFAULT_DIR.get(provider, "")
        where_note = f" ({where})" if where else ""
        if status.logged_in is False:
            lines.append(
                (
                    False,
                    f"{provider} profile {profile.id}{tag}{where_note}: not signed in",
                    f"Run: {login_hint(provider, profile.dir)}",
                )
            )
        elif status.logged_in is True:
            if profile.email and status.email and profile.email.lower() != status.email.lower():
                lines.append(
                    (
                        None,
                        f"{provider} profile {profile.id}{tag}: expects {profile.email}, "
                        f"currently signed in as {status.email}",
                        f"Run: {login_hint(provider, profile.dir, switch=True)}",
                    )
                )
            else:
                email_hint = f" [{profile.email}]" if profile.email and not status.email else ""
                lines.append(
                    (
                        True,
                        f"{provider} profile {profile.id}{tag}: {status.summary()}"
                        f"{email_hint}{where_note}",
                        "",
                    )
                )
        else:
            lines.append(
                (
                    None,
                    f"{provider} profile {profile.id}{tag}{where_note}: {status.summary()}",
                    "",
                )
            )
        if (
            profile.supports_dir
            and profile.dir_path is not None
            and not generator.hook_installed(provider, config_dir=profile.dir_path)
        ):
            lines.append(
                (
                    False,
                    f"{provider} guard ({profile.id}): missing in {profile.dir}",
                    "Run: mobile-harness rules sync --hooks",
                )
            )
    return lines


def project_lines(cfg: dict[str, Any]) -> list[tuple[bool | None, str, str]]:
    """Project-level check: are the chosen provider profiles valid and signed in as expected?"""
    allowed = cfg.get("privacy", {}).get("allowed_providers", list(PROVIDERS))
    lines: list[tuple[bool | None, str, str]] = []
    for provider in allowed:
        pid = selected_id(cfg, provider)
        if not pid:
            continue
        profile = for_provider(cfg, provider).get(pid)
        if profile is None:
            lines.append(
                (
                    False,
                    f"{provider} profile: {pid} is not in [provider_profiles.{provider}]",
                    "Run: mobile-harness profiles list",
                )
            )
            continue
        status = auth_status(provider, profile.dir)
        if status.logged_in is False:
            lines.append(
                (
                    False,
                    f"{provider} profile {profile.id}: not signed in",
                    f"Run: {login_hint(provider, profile.dir)}",
                )
            )
        elif (
            status.logged_in is True
            and profile.email
            and status.email
            and profile.email.lower() != status.email.lower()
        ):
            lines.append(
                (
                    False,
                    f"{provider} profile {profile.id}: this project expects {profile.email}, "
                    f"but {provider} is signed in as {status.email}",
                    f"Run: {login_hint(provider, profile.dir, switch=True)}",
                )
            )
        else:
            lines.append((True, f"{provider} profile: {profile.label()}", ""))
    return lines
