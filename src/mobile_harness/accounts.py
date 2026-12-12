"""GitHub accounts per project: the right name, email and key in each repository.

You may use more than one GitHub account, for example a personal one and a work one.
mobile-harness keeps a short list of them in the global config, and each project picks
one. Picking one changes only that repository's own git config:

- `user.name` and `user.email`, so commits carry the right identity;
- for an SSH remote, the account's key (`core.sshCommand`);
- for an HTTPS remote, a credential helper that asks the GitHub CLI (gh) for that
  account's token when git needs one.

mobile-harness stores no tokens and never hands one to an agent: gh keeps them.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import proc
from .core import snapshot
from .paths import ProjectPaths

GH_TIMEOUT_S = 20
# ssh://[user@]host[:port]/owner/repo, and git's short form [user@]host:owner/repo
SSH_URL = re.compile(r"^ssh://(?:[^@/\s]+@)?([^:/\s]+)(?::\d+)?/([^\s]+?)(?:\.git)?/?$")
SCP_URL = re.compile(r"^(?:[^@/\s]+@)?([^:/\s]+):(?!/)([^\s]+?)(?:\.git)?/?$")
HTTPS_URL = re.compile(r"^https?://(?:[^@/\s]+@)?([^/:\s]+)(?::\d+)?/([^\s]+?)(?:\.git)?/?$")
ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


@dataclass(frozen=True)
class Account:
    id: str  # your name for it: personal, work...
    login: str  # the GitHub user name
    name: str  # the commit author name
    email: str  # the commit email
    host: str = "github.com"
    ssh_key: str = ""  # the private key, for SSH remotes

    @property
    def key_path(self) -> Path | None:
        return Path(self.ssh_key).expanduser() if self.ssh_key else None

    def to_cfg(self) -> dict[str, str]:
        data = {"login": self.login, "name": self.name, "email": self.email, "host": self.host}
        if self.ssh_key:
            data["ssh_key"] = self.ssh_key
        return data

    def label(self) -> str:
        return f"{self.id} ({self.login} on {self.host}, {self.email})"


def load(cfg: dict[str, Any]) -> dict[str, Account]:
    accounts = {}
    for key, value in (cfg.get("accounts") or {}).items():
        if isinstance(value, dict):
            accounts[key] = Account(
                key,
                str(value.get("login", "")),
                str(value.get("name", "")),
                str(value.get("email", "")),
                str(value.get("host") or "github.com"),
                str(value.get("ssh_key", "")),
            )
    return accounts


def problems(cfg: dict[str, Any]) -> list[str]:
    """Config problems, for `config.validate`."""
    found = []
    accounts = load(cfg)
    for account in accounts.values():
        if not ID.match(account.id):
            found.append(f"accounts.{account.id}: use lowercase letters, digits, - or _")
        if not account.login or not account.name:
            found.append(f"accounts.{account.id} needs login and name")
        if "@" not in account.email:
            found.append(f"accounts.{account.id}.email is not an email address")
    chosen = str(cfg.get("git", {}).get("account", "") or "")
    if chosen and chosen not in accounts:
        found.append(f"git.account is {chosen}, which is not in [accounts]")
    return found


# ---- the repository ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Remote:
    url: str
    host: str  # as written: an SSH alias such as github.com-work stays as it is
    path: str  # owner/repo
    ssh: bool

    @property
    def owner(self) -> str:
        return self.path.split("/", 1)[0]


def parse_remote(url: str) -> Remote | None:
    """A GitHub-style remote, or None (a local path, a file:// URL...)."""
    url = url.strip()
    if match := HTTPS_URL.match(url):
        return Remote(url, match.group(1).lower(), match.group(2), ssh=False)
    match = SSH_URL.match(url) or (SCP_URL.match(url) if "://" not in url else None)
    # One letter before the colon is a Windows drive (C:\repo), as git reads it too.
    if match is None or len(match.group(1)) == 1:
        return None
    return Remote(url, match.group(1).lower(), match.group(2).lstrip("/"), ssh=True)


def remote(root: Path) -> Remote | None:
    """The origin remote, or the first one."""
    names = snapshot.git(root, "remote", check=False).stdout.split()
    if not names:
        return None
    name = "origin" if "origin" in names else names[0]
    url = snapshot.git(root, "remote", "get-url", name, check=False).stdout.strip()
    return parse_remote(url) if url else None


def local_values(root: Path, key: str) -> list[str]:
    result = snapshot.git(root, "config", "--local", "--get-all", key, check=False)
    return result.stdout.splitlines() if result.ok else []


def effective_value(root: Path, key: str) -> str:
    return snapshot.git(root, "config", "--get", key, check=False).stdout.strip()


def helper_command(account: Account) -> str:
    """The credential helper: gh gives git this account's token, nothing is stored."""
    python = Path(sys.executable).as_posix()
    return (
        f'!"{python}" -m mobile_harness git-credential --host {account.host} '
        f"--login {account.login}"
    )


def ssh_command(account: Account) -> str:
    key = account.key_path.as_posix() if account.key_path else ""
    return f'ssh -i "{key}" -o IdentitiesOnly=yes'


def settings(account: Account, where: Remote | None) -> tuple[dict[str, list[str]], list[str]]:
    """The repository's git config for this account (key -> values), and notes."""
    wanted = {"user.name": [account.name], "user.email": [account.email]}
    notes = []
    if where is None:
        notes.append("No remote yet: only the commit name and email are set.")
    elif where.ssh:
        if where.host != account.host:
            notes.append(
                f"The remote uses the SSH host {where.host}; your ~/.ssh/config picks its key."
            )
        elif account.ssh_key:
            wanted["core.sshCommand"] = [ssh_command(account)]
        else:
            notes.append(f"{account.id} has no SSH key, so git uses your default key.")
    elif where.host == account.host:
        base = f"credential.https://{account.host}"
        # An empty helper first clears the helpers from your global config, for this
        # repository only, so a saved token of another account is not used.
        wanted[f"{base}.helper"] = ["", helper_command(account)]
        wanted[f"{base}.username"] = [account.login]
    else:
        notes.append(f"The remote is on {where.host}, not {account.host}.")
    return wanted, notes


# ---- planning and applying ----------------------------------------------------------------


def _state_path(root: Path) -> Path:
    return ProjectPaths(root).dir / "account.json"


def state(root: Path) -> dict[str, Any]:
    try:
        data = json.loads(_state_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


@dataclass
class Plan:
    account: Account | None  # None: back to the computer's own settings
    changes: dict[str, tuple[list[str], list[str]]] = field(default_factory=dict)  # old, new
    notes: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)  # keys you changed by hand: left alone

    def lines(self) -> list[str]:
        out = []
        for key, (old, new) in self.changes.items():
            before = ", ".join(repr(v) for v in old) if old else "(not set)"
            after = ", ".join(repr(v) for v in new) if new else "(not set)"
            out.append(f"  {key}: {before} -> {after}")
        return out


def plan(root: Path, account: Account | None) -> Plan:
    """What changes in the repository's git config to use this account (None: none)."""
    record = state(root)
    ours: dict[str, list[str]] = record.get("set", {})
    before: dict[str, list[str]] = record.get("previous", {})
    result = Plan(account)
    wanted: dict[str, list[str]] = {}
    if account is not None:
        wanted, result.notes = settings(account, remote(root))
    for key, values in ours.items():
        if key in wanted:
            continue
        current = local_values(root, key)
        if current != values:
            result.kept.append(key)  # you changed it by hand: it is yours now
        elif current != before.get(key, []):
            result.changes[key] = (current, list(before.get(key, [])))
    for key, values in wanted.items():
        current = local_values(root, key)
        if current != values:
            result.changes[key] = (current, values)
    return result


def apply(root: Path, chosen: Plan) -> Path | None:
    """Change the repository's git config, after a backup. Returns the backup file.

    The state remembers, for each key mobile-harness changed, what it wrote and what was
    there before, so another account or `account use none` can give it back.
    """
    record = state(root)
    ours: dict[str, list[str]] = dict(record.get("set", {}))
    before: dict[str, list[str]] = dict(record.get("previous", {}))
    backup = None
    if chosen.changes:
        backup = ProjectPaths(root).new_backup("git-config")
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(snapshot.git_path(root, "config"), backup)
    for key, (old, new) in chosen.changes.items():
        before.setdefault(key, old)
        snapshot.git(root, "config", "--local", "--unset-all", key, check=False)
        for value in new:
            snapshot.git(root, "config", "--local", "--add", key, value)
        if new == before[key]:  # given back
            before.pop(key)
            ours.pop(key, None)
        else:
            ours[key] = new
    for key in chosen.kept:
        ours.pop(key, None)
        before.pop(key, None)
    path = _state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    snapshot.ensure_excluded(root)
    data = {
        "account": chosen.account.id if chosen.account else "",
        "set": ours,
        "previous": before,
    }
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return backup


# ---- gh ---------------------------------------------------------------------------------------


def gh_available() -> bool:
    return shutil.which("gh") is not None


def gh_token(account: Account) -> str | None:
    """The account's token from gh, for the credential helper only. Never logged."""
    if not gh_available():
        return None
    result = proc.run(
        ["gh", "auth", "token", "--hostname", account.host, "--user", account.login],
        timeout=GH_TIMEOUT_S,
    )
    token = result.stdout.strip()
    return token if result.ok and token else None


def gh_active_login(host: str = "github.com") -> str:
    """The account gh uses now (read from gh's config, no network)."""
    if not gh_available():
        return ""
    result = proc.run(["gh", "config", "get", "-h", host, "user"], timeout=GH_TIMEOUT_S)
    return result.stdout.strip() if result.ok else ""


def gh_logins(host: str = "github.com") -> list[str]:
    """The accounts gh is signed in to on this host."""
    if not gh_available():
        return []
    result = proc.run(["gh", "auth", "status", "--json", "hosts"], timeout=GH_TIMEOUT_S)
    try:
        hosts = json.loads(result.stdout).get("hosts", {})
    except (ValueError, AttributeError):
        return []
    entries = hosts.get(host, []) if isinstance(hosts, dict) else []
    return [str(e["login"]) for e in entries if isinstance(e, dict) and e.get("login")]


def ssh_keys(home: Path | None = None) -> list[str]:
    """Private keys in ~/.ssh that have a .pub next to them."""
    folder = (home or Path.home()) / ".ssh"
    if not folder.is_dir():
        return []
    return sorted(
        f"~/.ssh/{pub.stem}" for pub in folder.glob("*.pub") if (folder / pub.stem).is_file()
    )


def chosen_id(root: Path, cfg: dict[str, Any]) -> str:
    """The account this project uses: from its config, else from what was applied."""
    return str(cfg.get("git", {}).get("account", "") or "") or str(
        state(root).get("account", "") or ""
    )


def gh_env(root: Path, cfg: dict[str, Any]) -> dict[str, str]:
    """For gh commands mobile-harness itself runs (never an agent): act as the project's
    account even when gh's active account is another one. The token goes only into that
    one gh process; it is never logged or written anywhere."""
    account = load(cfg).get(chosen_id(root, cfg))
    if account is None or gh_active_login(account.host) == account.login:
        return {}
    token = gh_token(account)
    if token is None:
        return {}
    return {("GH_TOKEN" if account.host == "github.com" else "GH_ENTERPRISE_TOKEN"): token}


# ---- doctor -------------------------------------------------------------------------------


def global_lines(cfg: dict[str, Any]) -> list[tuple[bool | None, str, str]]:
    """Each account: is its key there, and is gh signed in to it?"""
    lines: list[tuple[bool | None, str, str]] = []
    signed_in: dict[str, list[str]] = {}
    for account in load(cfg).values():
        key = account.key_path
        if key is not None and not key.is_file():
            lines.append(
                (
                    False,
                    f"{account.id}: the SSH key {account.ssh_key} is missing",
                    f"mobile-harness account add {account.id} ... --ssh-key <private key>",
                )
            )
            continue
        if account.host not in signed_in:
            signed_in[account.host] = gh_logins(account.host)
        if account.login in signed_in[account.host]:
            lines.append((True, f"{account.id}: {account.login}, gh signed in", ""))
        elif account.ssh_key:
            lines.append((True, f"{account.id}: {account.login}, key {account.ssh_key}", ""))
        else:
            lines.append(
                (
                    None,
                    f"{account.id}: gh is not signed in as {account.login} (HTTPS remotes need it)",
                    f"gh auth login --hostname {account.host}",
                )
            )
    return lines


def doctor_lines(root: Path, cfg: dict[str, Any]) -> list[tuple[bool | None, str, str]]:
    """(ok, detail, fix): ok is True, False (a problem) or None (a note)."""
    chosen = chosen_id(root, cfg)
    if not chosen:
        return []
    accounts = load(cfg)
    account = accounts.get(chosen)
    if account is None:
        return [
            (
                False,
                f"git.account is {chosen}, not one of your accounts",
                "mobile-harness account list",
            )
        ]
    fix = f"mobile-harness account use {account.id}"
    lines: list[tuple[bool | None, str, str]] = []
    email = effective_value(root, "user.email")
    if email == account.email:
        lines.append((True, f"commits as {account.name} <{account.email}> ({account.id})", ""))
    else:
        lines.append((False, f"commits as {email or '(no email)'}, not {account.email}", fix))
    where = remote(root)
    if where is not None and where.ssh and where.host == account.host and account.ssh_key:
        key = account.key_path
        if key is None or not key.is_file():
            lines.append(
                (False, f"the SSH key {account.ssh_key} is missing", "Fix ssh_key in [accounts]")
            )
        elif effective_value(root, "core.sshCommand") != ssh_command(account):
            lines.append((False, f"git does not use the key {account.ssh_key}", fix))
        else:
            lines.append((True, f"pushes with the key {account.ssh_key}", ""))
    elif where is not None and not where.ssh and where.host == account.host:
        helpers = local_values(root, f"credential.https://{account.host}.helper")
        if helper_command(account) not in helpers:
            lines.append((False, f"git does not ask gh for {account.login}'s token", fix))
        elif not gh_available():
            lines.append(
                (False, "the GitHub CLI (gh) is not installed", "Install gh, then sign in")
            )
        elif gh_token(account) is None:
            lines.append(
                (
                    False,
                    f"gh is not signed in as {account.login}",
                    f"gh auth login --hostname {account.host}",
                )
            )
        else:
            lines.append((True, f"pushes as {account.login} (the token stays in gh)", ""))
    active = gh_active_login(account.host)
    if active and active != account.login:
        lines.append(
            (
                None,
                f"gh in your terminal acts as {active}, and this project uses {account.login}",
                f"gh auth switch --hostname {account.host} --user {account.login}",
            )
        )
    return lines
