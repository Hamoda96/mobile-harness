"""Test accounts: logins on a test server that the device tester may use.

A test account has a name ("qa"), a user name, a password, and a note on what it is for
("a premium user on staging"). The password is kept in your system's credential store
(the macOS keychain, the Secret Service, or the Windows Credential Manager); the name,
the user name and the note in `.mobile-harness/test-accounts.json`.

No agent sees a password. In a device test, the tester names the account and the app's
text field, and the harness types the password itself through agent-device, which reads
it from stdin and prints it as [REDACTED] (the `fill_test_account` tool of the harness's
own MCP server, see mcp/server.py). See docs/device-testing.md.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import credstore, proc
from .core import device_session
from .paths import PROJECT_DIRNAME

FILE = "test-accounts.json"
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
REF = re.compile(r"^@e[0-9]{1,6}$")  # a ref from the tester's latest agent-device snapshot
FIELDS = ("username", "password")
SERVER = "mobile-harness"  # the MCP server whose tool types them
TOOL = "fill_test_account"
TIMEOUT_S = 90
MIN_SCRUB = 4  # shorter passwords are not searched for in the tester's answer
HIDDEN = "[REDACTED]"

Runner = Callable[..., proc.Result]


@dataclass(frozen=True)
class TestAccount:
    __test__ = False  # not a test case, for test runners that collect by name

    name: str
    username: str
    note: str = ""


class AccountError(ValueError):
    """A test account cannot be saved as given; the message says why."""


def path(root: Path) -> Path:
    return root / PROJECT_DIRNAME / FILE


def _data(root: Path) -> dict[str, Any]:
    try:
        data = json.loads(path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(root: Path, data: dict[str, Any]) -> None:
    target = path(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporary, target)


def _accounts(data: dict[str, Any]) -> dict[str, Any]:
    accounts = data.get("accounts")
    return accounts if isinstance(accounts, dict) else {}


def _project_id(data: dict[str, Any]) -> str:
    """The key of this project's passwords in the credential store (made once)."""
    found = str(data.get("id", ""))
    return found if re.fullmatch(r"[0-9a-f]{12}", found) else ""


def secret_name(project_id: str, name: str) -> str:
    return f"test-account/{project_id}/{name}"


def load(root: Path) -> list[TestAccount]:
    accounts = []
    for name, entry in sorted(_accounts(_data(root)).items()):
        if NAME.match(str(name)) and isinstance(entry, dict):
            accounts.append(
                TestAccount(str(name), str(entry.get("username", "")), str(entry.get("note", "")))
            )
    return accounts


def find(root: Path, name: str) -> TestAccount | None:
    return next((a for a in load(root) if a.name == name), None)


def password(root: Path, name: str) -> str | None:
    """The saved password, for the harness only: it is never printed or given to an agent."""
    project_id = _project_id(_data(root))
    if not project_id or find(root, name) is None:
        return None
    try:
        return credstore.get(secret_name(project_id, name))
    except credstore.StoreError:
        return None


def has_password(root: Path, name: str) -> bool:
    return bool(password(root, name))


def check(name: str, username: str, note: str) -> None:
    if not NAME.match(name):
        raise AccountError(
            "A test account's name is 1 to 32 lowercase letters, digits or dashes, like qa."
        )
    if not username.strip() or len(username) > 200 or "\n" in username:
        raise AccountError("Give the user name the app asks for (one line).")
    if len(note) > 300 or "\n" in note:
        raise AccountError("Keep the note to one line.")


def save(root: Path, account: TestAccount, new_password: str | None) -> None:
    """Add or change a test account. `new_password` None keeps the saved one."""
    check(account.name, account.username, account.note)
    data = _data(root)
    project_id = _project_id(data) or secrets.token_hex(6)
    if new_password is not None:
        if not new_password:
            raise AccountError("The password is empty.")
        credstore.put(secret_name(project_id, account.name), new_password)
    accounts = _accounts(data)
    accounts[account.name] = {"username": account.username.strip(), "note": account.note.strip()}
    _write(root, {"id": project_id, "accounts": accounts})


def remove(root: Path, name: str) -> bool:
    data = _data(root)
    accounts = _accounts(data)
    if name not in accounts:
        return False
    project_id = _project_id(data)
    if project_id:
        with contextlib.suppress(credstore.StoreError):
            credstore.delete(secret_name(project_id, name))
    del accounts[name]
    _write(root, {**data, "accounts": accounts})
    return True


def remove_all(root: Path) -> int:
    """Delete every test account of the project, passwords included (uninstall)."""
    names = [a.name for a in load(root)]
    for name in names:
        remove(root, name)
    path(root).unlink(missing_ok=True)
    return len(names)


# ---- keeping passwords out of what the harness saves -----------------------------------------


def scrub_text(text: str, hidden: list[str]) -> str:
    for value in sorted({v for v in hidden if len(v) >= MIN_SCRUB}, key=len, reverse=True):
        text = text.replace(value, HIDDEN)
    return text


def scrub(root: Path, data: Any, hidden: list[str] | None = None) -> Any:
    """`data` with every saved password replaced by [REDACTED], in every string."""
    values = (
        hidden if hidden is not None else [p for a in load(root) if (p := password(root, a.name))]
    )
    if not values:
        return data
    if isinstance(data, str):
        return scrub_text(data, values)
    if isinstance(data, list):
        return [scrub(root, item, values) for item in data]
    if isinstance(data, dict):
        return {key: scrub(root, value, values) for key, value in data.items()}
    return data


# ---- typing one into the app ------------------------------------------------------------------


def agent_device_argv() -> list[str] | None:
    """agent-device's command line, the same pinned version the MCP server runs."""
    from .mcp import catalog

    server = next((s for s in catalog.DEVICE_SERVERS if s.name == "agent-device"), None)
    if server is None or not server.args or server.args[-1] != "mcp":
        return None
    exe = shutil.which(server.command)
    return [exe, *server.args[:-1]] if exe else None


def fill(
    root: Path,
    account: str,
    field: str,
    target: str,
    runner: Runner | None = None,
) -> tuple[bool, str]:
    """Type a test account's user name or password into the app's field, in the device test
    that runs now. The answer never holds the password."""
    session = device_session.current(root)
    if session is None:
        return False, "No device test is running. Test accounts are typed only during one."
    if field not in FIELDS:
        return False, 'field must be "username" or "password".'
    if not REF.match(target):
        return False, "Give the text field as a ref from your latest snapshot, like @e7."
    found = find(root, account)
    if found is None:
        names = ", ".join(a.name for a in load(root)) or "none"
        return False, f"No test account named {account!r}. Test accounts: {names}."
    if (
        not session.device_id
        or not session.agent_session
        or session.platform
        not in (
            "android",
            "ios",
        )
    ):
        return False, "This device test did not record its device. Ask the Lead to run it again."
    text = found.username if field == "username" else password(root, account)
    if not text:
        return False, (
            f"The password of {account} is not saved on this computer. The user saves it in "
            f"their terminal: mobile-harness test-accounts add {account}"
        )
    base = agent_device_argv()
    if base is None:
        return False, "agent-device cannot run here: Node.js (npx) is not installed."
    id_flag = "--serial" if session.platform == "android" else "--udid"
    argv = [
        *base,
        "fill",
        target,
        "--text-stdin",
        "--json",
        "--session",
        session.agent_session,
        "--platform",
        session.platform,
        id_flag,
        session.device_id,
    ]
    result = (runner or proc.run)(
        argv,
        cwd=root,
        env={"AGENT_DEVICE_NO_UPDATE_NOTIFIER": "1"},
        timeout=TIMEOUT_S,
        input_text=text,
    )
    hidden = [text] if field == "password" else []
    output = scrub_text(f"{result.stdout}\n{result.stderr}".strip(), hidden)
    if len(output) > 1500:
        output = output[:1500] + "..."
    if result.timed_out:
        return False, f"agent-device did not finish in {TIMEOUT_S} seconds."
    if not result.ok:
        return False, f"agent-device could not type it. Its answer:\n{output}"
    what = "user name" if field == "username" else "password"
    return True, f"Typed the {what} of test account {account} into {target}."


# ---- what people and agents are told -----------------------------------------------------------


def describe(root: Path) -> list[str]:
    accounts = load(root)
    if not accounts:
        return [
            "No test accounts. When the app needs a login to try a change, add one (on a test "
            "server, never a real account): mobile-harness test-accounts add qa"
        ]
    lines = [f"Test accounts (passwords in {credstore.describe()}):"]
    for account in accounts:
        saved = "password saved" if has_password(root, account.name) else "no password saved"
        note = f". {account.note}" if account.note else ""
        lines.append(f"  {account.name}: {account.username} ({saved}){note}")
    return lines


def status(root: Path) -> list[tuple[bool | None, str, str]]:
    """Doctor lines: (ok, detail, fix). None for ok means a warning."""
    from . import mcp

    accounts = load(root)
    if not accounts:
        return []
    lines: list[tuple[bool | None, str, str]] = []
    ready = [a.name for a in accounts if has_password(root, a.name)]
    for account in accounts:
        if account.name not in ready:
            lines.append(
                (
                    False,
                    f"{account.name}: no password saved in {credstore.describe()}",
                    f"mobile-harness test-accounts add {account.name}",
                )
            )
    if ready:
        lines.append((True, f"{', '.join(ready)} (passwords in {credstore.describe()})", ""))
        clis = mcp.device_test_clis(root)
        missing = [c for c in clis if not mcp.has_server(root, c, mcp.HARNESS_SERVER)]
        if not clis:
            lines.append(
                (
                    None,
                    "only agent device tests use them, and agent-device is not set up",
                    "mobile-harness mcp add agent-device",
                )
            )
        elif missing:
            lines.append(
                (
                    None,
                    f"the tester cannot log in with {', '.join(missing)}: mobile-harness's own "
                    "MCP server is not there",
                    "mobile-harness mcp add mobile-harness",
                )
            )
    return lines


def tester_note(root: Path, *, can_type: bool) -> str:
    """The test accounts part of the tester's instructions ("" without accounts)."""
    accounts = [a for a in load(root) if has_password(root, a.name)]
    if not accounts:
        return ""
    if not can_type:
        return (
            "\n## Test accounts\n\n"
            "The user saved test accounts, but the tool that types them is not set up for "
            "you. If the app needs a login, stop there: those checks are could_not_check, and "
            "say in could_not that the mobile-harness MCP server is missing.\n"
        )
    listed = "\n".join(
        f"- {a.name}: user name {a.username}" + (f". {a.note}" if a.note else "") for a in accounts
    )
    return (
        "\n## Test accounts\n\n"
        "Log in with one of these when the app asks. They are accounts on a test server.\n"
        f"{listed}\n\n"
        f"To type a user name or a password, use the `{TOOL}` tool (server {SERVER}): the "
        'account, the field ("username" or "password"), and the ref of the app\'s text field '
        "from your latest snapshot, like @e7. The harness types it for you; you never see "
        "the password. Never type a password yourself, never guess one, and never write one "
        "in your answer. Take a new snapshot after it.\n"
    )
