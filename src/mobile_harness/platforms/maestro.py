"""Maestro flows as the project's device regression suite, for zero tokens.

- The suite is the project's `.maestro/` folder: each flow file there is one regression
  test. Subflows (like the saved login) live in `.maestro/subflows/` and only run when a
  flow calls them.
- Before a tester agent tries a change on the device, the harness runs the suite itself
  on that device. A failing flow fails the device test.
- The tester writes a Maestro flow for each criterion it checked, and the login steps as
  a subflow. They are proposals: `mobile-harness flows keep` adds them to `.maestro/`.
- Passwords never go in a flow file. A flow reads `${MAESTRO_MH_USERNAME}` and
  `${MAESTRO_MH_PASSWORD}`; the harness puts the test account's values in Maestro's
  environment when it runs the suite (Maestro reads shell variables named MAESTRO_*), so
  they are not on a command line either.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import proc, testaccounts
from .quiet import ENV

FOLDER = ".maestro"
SUBFLOWS = "subflows"
LOGIN = "login.yaml"
USER_VAR = "MAESTRO_MH_USERNAME"
PASSWORD_VAR = "MAESTRO_MH_PASSWORD"
SUFFIXES = (".yaml", ".yml")
MAX_FLOW_BYTES = 64 * 1024
MAX_FLOWS = 20
APP_ID = re.compile(r"^appId:\s*\S+", re.M)
SEPARATOR = re.compile(r"^---\s*$", re.M)
RUN_FLOW = re.compile(r"(runFlow:\s*(?:file:\s*)?)['\"]?(?:\./)?login\.ya?ml['\"]?")
INSTALL = "Install Maestro: https://docs.maestro.dev/getting-started/installing-maestro"


@dataclass
class FlowResult:
    name: str
    status: str  # PASS | FAIL
    message: str = ""


@dataclass
class SuiteRun:
    status: str  # PASS | FAIL | SKIPPED | ENVIRONMENT
    message: str
    flows: list[FlowResult] = field(default_factory=list)
    tail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "message": self.message,
            "flows": [vars(flow) for flow in self.flows],
        }


def find() -> str | None:
    """The maestro command: on PATH, else where its installer puts it."""
    found = shutil.which("maestro")
    if found:
        return found
    name = "maestro.bat" if sys.platform == "win32" else "maestro"
    candidate = Path.home() / ".maestro" / "bin" / name
    return str(candidate) if candidate.is_file() else None


def suite(root: Path) -> list[str]:
    """The regression flows: the flow files directly in .maestro/ (config.yaml is not one)."""
    folder = root / FOLDER
    if not folder.is_dir():
        return []
    return sorted(
        f"{FOLDER}/{path.name}"
        for path in folder.iterdir()
        if path.is_file() and path.suffix in SUFFIXES and path.stem != "config"
    )


def login_env(root: Path, account: str = "") -> tuple[dict[str, str], str]:
    """The test account's user name and password for the login subflow, and its name."""
    accounts = [a for a in testaccounts.load(root) if testaccounts.has_password(root, a.name)]
    chosen = next((a for a in accounts if a.name == account), None) if account else None
    chosen = chosen or (accounts[0] if accounts else None)
    if chosen is None:
        return {}, ""
    secret = testaccounts.password(root, chosen.name)
    if secret is None:
        return {}, ""
    return {USER_VAR: chosen.username, PASSWORD_VAR: secret}, chosen.name


def parse_junit(text: str) -> list[FlowResult]:
    """Flow results from Maestro's JUnit report."""
    try:
        tree = ElementTree.fromstring(text)
    except ElementTree.ParseError:
        return []
    results = []
    for case in tree.iter("testcase"):
        failure = case.find("failure")
        status = str(case.get("status") or "")
        failed = failure is not None or status in ("ERROR", "CANCELED", "STOPPED")
        message = " ".join((failure.text or "").split())[:300] if failure is not None else ""
        results.append(
            FlowResult(
                str(case.get("name") or case.get("id") or "a flow"),
                "FAIL" if failed else "PASS",
                message,
            )
        )
    return results


def _tail(result: proc.Result, lines: int = 30) -> str:
    return "\n".join((result.stdout + "\n" + result.stderr).strip().splitlines()[-lines:])


def run_suite(
    root: Path,
    device_id: str,
    *,
    account: str = "",
    timeout_s: float = 20 * 60,
) -> SuiteRun:
    """Run the project's regression flows on one device. The caller holds its lock."""
    flows = suite(root)
    if not flows:
        return SuiteRun("SKIPPED", "No Maestro flows in .maestro/.")
    maestro = find()
    if maestro is None:
        return SuiteRun(
            "ENVIRONMENT", f"The Maestro flows did not run: maestro was not found. {INSTALL}"
        )
    env, used = login_env(root, account)
    with tempfile.TemporaryDirectory(prefix="mh-maestro-") as folder:
        report = Path(folder) / "report.xml"
        argv = [
            maestro,
            "test",
            "--device",
            device_id,
            "--format",
            "junit",
            "--output",
            str(report),
            FOLDER,
        ]
        out = proc.run(argv, cwd=root, env={**ENV, **env}, timeout=timeout_s)
        try:
            text = report.read_text(encoding="utf-8")
        except OSError:
            text = ""
    secrets = [env[PASSWORD_VAR]] if PASSWORD_VAR in env else []
    tail = testaccounts.scrub_text(_tail(out), secrets) if secrets else _tail(out)
    if out.timed_out:
        return SuiteRun(
            "ENVIRONMENT",
            f"The Maestro flows did not finish in {timeout_s // 60:.0f} min.",
            tail=tail,
        )
    results = parse_junit(text)
    for result in results:
        if secrets:
            result.message = testaccounts.scrub_text(result.message, secrets)
    if not results:
        if out.ok:
            return SuiteRun("SKIPPED", "Maestro ran no flow.", tail=tail)
        last = tail.splitlines()[-1] if tail else f"exit code {out.returncode}"
        return SuiteRun("ENVIRONMENT", f"The Maestro flows could not run: {last[:200]}", tail=tail)
    failed = [r for r in results if r.status == "FAIL"]
    login = f" (logged in as test account {used})" if used else ""
    if failed:
        first = failed[0]
        message = (
            f"Regression: {len(failed)} of {len(results)} Maestro flow(s) failed{login}. "
            f"First: {first.name}: {first.message or 'failed'}"
        )
        return SuiteRun("FAIL", message, results, tail)
    return SuiteRun(
        "PASS", f"Regression: all {len(results)} Maestro flow(s) passed{login}.", results, tail
    )


# ---- flows the tester proposes -------------------------------------------------------------


def check_flow(path: Path, secrets: list[str]) -> str:
    """Why a proposed flow cannot be kept, or ""."""
    if path.is_symlink() or not path.is_file():
        return "not a file"
    if path.suffix not in SUFFIXES:
        return "not a .yaml file"
    if path.stat().st_size > MAX_FLOW_BYTES:
        return "too big"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return "not readable text"
    if any(
        secret and len(secret) >= testaccounts.MIN_SCRUB and secret in text for secret in secrets
    ):
        return "it contains a password (use ${MAESTRO_MH_PASSWORD})"
    if not APP_ID.search(text) or not SEPARATOR.search(text):
        return "not a Maestro flow (no appId header and ---)"
    return ""


def collect_flows(
    named: list[str], folder: Path, keep: Path, root: Path, secrets: list[str]
) -> tuple[list[str], list[str]]:
    """Move the tester's proposed flows from its evidence folder to `keep`."""
    from ..core.device_session import inside

    kept: list[str] = []
    rejected: list[str] = []
    for name in dict.fromkeys(n for n in named if n.strip()):
        source = Path(name).expanduser()
        source = source if source.is_absolute() else folder / source
        why = "" if inside(str(source), str(folder)) else "not in the evidence folder"
        why = why or check_flow(source, secrets)
        if not why and len(kept) >= MAX_FLOWS:
            why = f"more than {MAX_FLOWS} flows"
        if why:
            rejected.append(f"{name}: {why}")
            continue
        keep.mkdir(parents=True, exist_ok=True)
        stem = re.sub(r"[^\w.-]+", "-", source.stem).strip("-.")[:50] or "flow"
        target = keep / f"{stem}{source.suffix}"
        shutil.move(str(os.path.realpath(source)), str(target))
        kept.append(target.relative_to(root).as_posix())
    return kept, rejected


def keep_flows(root: Path, files: list[Path], prefix: str) -> list[str]:
    """Add proposed flows to the project's .maestro/ folder: the login as a subflow, the
    others as regression flows named after the task. Never overwrites a file."""
    folder = root / FOLDER
    added: list[str] = []
    for source in files:
        text = source.read_text(encoding="utf-8")
        if source.stem.lower() == "login":
            target = folder / SUBFLOWS / LOGIN
        else:
            target = folder / f"{prefix}-{source.stem}{source.suffix}"
            text = RUN_FLOW.sub(rf"\g<1>{SUBFLOWS}/{LOGIN}", text)
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        added.append(target.relative_to(root).as_posix())
    return added
