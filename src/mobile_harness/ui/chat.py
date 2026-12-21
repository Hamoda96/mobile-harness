"""One guarded Lead per project, with independent sessions for each CLI profile."""

import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from .. import proc, tickets
from ..core import flow, snapshot
from ..core.ledger import Run
from ..core.locks import file_lock
from ..providers import AgentCall, profiles
from ..redact import redact
from ..rules import generator
from .registry import write_json


def stream_text(line: str) -> str:
    """Only assistant text, never tool payloads, thoughts or raw protocol frames."""
    try:
        event = json.loads(line)
    except ValueError:
        return ""
    if not isinstance(event, dict):
        return ""
    if event.get("type") == "assistant":
        blocks = event["message"]["content"]
        return "".join(b["text"] for b in blocks if b.get("type") == "text")
    if event.get("type") == "item.completed":
        item = event["item"]
        if item.get("type") == "agent_message":
            return item["text"]
    return ""


def terminate(child: subprocess.Popen) -> None:
    if child.poll() is not None:
        return
    if sys.platform == "win32":
        proc.run(["taskkill", "/PID", str(child.pid), "/T", "/F"], timeout=10)
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(child.pid, signal.SIGTERM)
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)


class Chat:
    def __init__(self, folder: Path):
        self.file = folder / "ui-chat.json"
        self.partial = ""
        self.busy = False
        self.child = None
        self.lock = threading.Lock()
        self.closed = False
        self.thread = None

    def history(self):
        if not self.file.exists():
            return {"messages": [], "sessions": {}}
        return json.loads(self.file.read_text("utf-8"))

    def start(self, h: flow.Harness, text: str):
        name = h.cfg["lead"]["provider"]
        if name not in h.cfg["privacy"]["allowed_providers"]:
            raise ValueError("Choose a Lead allowed by this project's privacy settings.")
        profile = profiles.selected(h.cfg, name) or profiles.Profile(name, "")
        if not generator.hook_installed(name, config_dir=profile.dir_path):
            raise ValueError(f"Install the {name} Guard hook with mobile-harness setup global.")
        if not (exe := h.registry[name].executable()):
            raise ValueError(f"Install {name} and sign in first.")
        with self.lock:
            if self.busy or self.closed:
                raise ValueError("The Lead is busy.")
            snapshot.ensure_excluded(h.root)
            self.busy = True
            self.thread = threading.Thread(
                target=self._turn, args=(h, text, profile, exe), daemon=True
            )
            self.thread.start()

    def _turn(self, h, text, profile, exe):
        try:
            with file_lock(self.file.with_suffix(".lock"), "Lead chat"):
                history = self.history()
                history["messages"].append({"role": "user", "text": redact(text)})
                write_json(self.file, history)
                try:
                    answer = self._run(h, text, profile, exe, history["sessions"])
                except Exception as exc:
                    answer = f"Lead stopped. {exc}"
                history["messages"].append({"role": "lead", "text": redact(answer)})
                write_json(self.file, history)
        finally:
            with self.lock:
                self.child = None
                self.partial = ""
                self.busy = False

    def _run(self, h, text, profile, exe, sessions):
        name = profile.provider
        provider = h.registry[name]
        if profile.email:
            status = profiles.auth_status(name, profile.dir)
            if status.logged_in is False or (
                status.email and status.email.lower() != profile.email.lower()
            ):
                raise ValueError(profiles.login_hint(name, profile.dir, switch=True))
        key = f"{name}/{profile.id}"
        resume = sessions.get(key)
        if resume and not re.fullmatch(r"[\w][\w.:-]{0,200}", resume):
            raise ValueError("Invalid Lead session.")
        prompt = (
            "You are the Lead. Follow this project's AGENTS.md and harness rules. "
            "Leave plan, guard and review decisions to the user in the office. "
            "The office shows this project's task board: read and change it only with "
            "`mobile-harness board` (`mobile-harness board --help`).\n" + text
        )
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("MOBILE_HARNESS_UI_")
            and k not in (flow.RUNNER_TOKEN_ENV, "MOBILE_HARNESS_TASK", *profiles.ENV_VAR.values())
        }
        env.update(provider.base_env, MOBILE_HARNESS_ROLE="lead", MOBILE_HARNESS_UI_LEAD="1")
        env.update(profile.env())
        flags = (
            {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
            if sys.platform == "win32"
            else {"start_new_session": True}
        )
        started = time.monotonic()
        task = h.store.active()
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as errors:
            call = AgentCall("lead", prompt, h.root, Path(tmp), write=True, resume=resume)
            if name == "claude":
                argv = [
                    exe,
                    "-p",
                    "--output-format",
                    "stream-json",
                    "--verbose",
                    "--allowedTools",
                    "Bash(mobile-harness task *)",
                    "Bash(mobile-harness board)",
                    "Bash(mobile-harness board *)",
                    *tickets.claude_tools(h.root, h.cfg, profile.dir_path),
                ]
                if resume:
                    argv += ["--resume", resume]
                stdin = prompt
            else:
                argv, stdin = provider.command(call, exe)
            with self.lock:
                if self.closed:
                    raise ValueError("Office closed.")
                child = self.child = subprocess.Popen(
                    argv,
                    cwd=h.root,
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=errors,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    **flags,
                )
            frames = []
            timer = threading.Timer(h.cfg["limits"]["agent_timeout_min"] * 60, terminate, [child])
            timer.start()
            try:
                with child:
                    if stdin:
                        child.stdin.write(stdin)
                    child.stdin.close()
                    for line in child.stdout:
                        frames.append(line)
                        if delta := stream_text(line):
                            self.partial += redact(delta)
                    child.wait()
            finally:
                timer.cancel()
            elapsed = time.monotonic() - started
            output = "".join(frames)
            if name == "claude":
                output = next((line for line in reversed(frames) if line.strip()), "{}")
            errors.seek(0)
            result = provider.parse(
                call,
                proc.Result(
                    argv,
                    child.returncode,
                    output,
                    errors.read(2000).decode(errors="replace"),
                    elapsed,
                ),
            )
            if result.session_id:
                sessions[key] = result.session_id
            h.ledger.record(
                Run(
                    task.id if task else None,
                    "lead",
                    name,
                    call.model,
                    "ok" if result.ok else "failed",
                    elapsed,
                    result.usage,
                    profile=profile.id,
                )
            )
            if not result.ok or child.returncode:
                return result.error_message or "Lead exited. Check your CLI sign-in."
            return result.text or self.partial or "Turn finished."

    def close(self):
        with self.lock:
            self.closed = True
            child = self.child
        if child:
            terminate(child)
        if self.thread:
            self.thread.join(timeout=4)
