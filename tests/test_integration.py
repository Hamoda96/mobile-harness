"""The real background runner and the real Claude provider, against a fake `claude` CLI."""

from __future__ import annotations

import json
import os
import stat
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import mobile_harness
from mobile_harness import config
from mobile_harness.config.schema import DEFAULT_GLOBAL, DEFAULT_PROJECT, deep_merge
from mobile_harness.core import flow
from mobile_harness.core.tasks import Size, State, TaskType
from mobile_harness.paths import ProjectPaths

from .helpers import TempHomeTestCase, git, make_repo

# A stand-in for `claude -p --output-format json --json-schema ...`. It answers by role.
FAKE_CLAUDE = r"""#!PYTHON
import json, os, sys
if "--version" in sys.argv:
    print("9.9.9 (Claude Code)")
    sys.exit(0)
prompt = sys.stdin.read()
role = os.environ.get("MOBILE_HARNESS_ROLE")
if role == "planner":
    out = {"status": "plan", "questions": [], "assumptions": [], "you_asked": ["Notes"],
           "steps": [{"n": 1, "text": "Write notes.txt", "files": ["notes.txt"], "acs": [1]}],
           "acceptance": [{"id": 1, "text": "notes.txt says hello", "evidence": "check"}],
           "risks": [], "suggested_size": "M", "blocked_reason": None}
elif role == "implementer":
    with open("notes.txt", "w") as handle:
        handle.write("hello\n")
    out = {"status": "done", "summary": "Wrote notes.txt", "files_changed": ["notes.txt"],
           "tests_added": [], "could_not": [], "notes": []}
else:
    assert "hello" in prompt, "QA sees the diff"
    out = {"verdict": "PASS", "summary": "Fine.", "findings": [],
           "acceptance": [{"id": 1, "status": "verified", "evidence": "notes.txt:1"}]}
print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "result": "ok", "session_id": "session-" + role, "total_cost_usd": 0.01,
                  "usage": {"input_tokens": 1200, "output_tokens": 300,
                            "cache_read_input_tokens": 5000, "cache_creation_input_tokens": 0},
                  "structured_output": out}))
"""


def _plan_text(h: flow.Harness) -> str:
    task = h.store.require_active()
    return json.dumps(h.load_json(task, "plan.json"))


@unittest.skipIf(sys.platform == "win32", "the fake CLI is a script with a shebang")
class BackgroundRunTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")
        git(self.root, "config", "user.email", "test@example.com")
        git(self.root, "config", "user.name", "Test")
        (self.root / "README.md").write_text("# App\n", encoding="utf-8")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "init")
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "claude"
        fake.write_text(FAKE_CLAUDE.replace("PYTHON", sys.executable), encoding="utf-8")
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        path = f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"
        # The runner is a new `python -m mobile_harness`: it must import this same code.
        source = str(Path(mobile_harness.__file__).resolve().parent.parent)
        pythonpath = os.pathsep.join(filter(None, [source, os.environ.get("PYTHONPATH")]))
        self._env = mock.patch.dict(os.environ, {"PATH": path, "PYTHONPATH": pythonpath})
        self._env.start()
        only_claude = {
            "privacy": {"allowed_providers": ["claude"]},
            "roles": {role: {"providers": ["claude"]} for role in ("planner", "implementer", "qa")},
        }
        config.save_global(deep_merge(DEFAULT_GLOBAL, only_claude))
        config.save_project(deep_merge(DEFAULT_PROJECT, {}), ProjectPaths(self.root).ensure())

    def tearDown(self) -> None:
        self._env.stop()
        super().tearDown()

    def wait_for_team(self, h: flow.Harness) -> None:
        deadline = time.monotonic() + 120
        task = h.store.require_active()
        while time.monotonic() < deadline and flow.runner_alive(h, task):
            time.sleep(0.3)
            self.collect_finished_runner(h, task)
            task = h.store.require_active()
        log = h.folder(task) / "runner.log"
        self.assertFalse(flow.runner_alive(h, task), log.read_text() if log.exists() else "")

    @staticmethod
    def collect_finished_runner(h: flow.Harness, task: object) -> None:
        # The runner is our child here (in real use its parent exits at once), so collect it
        # when it ends, as the system would.
        try:
            pid = int(json.loads(flow.runner_file(h, task).read_text())["pid"])  # type: ignore[arg-type]
            os.waitpid(pid, os.WNOHANG)
        except (OSError, ValueError, KeyError, ChildProcessError):
            pass

    def test_medium_task_runs_in_the_background(self) -> None:
        h = flow.Harness.open(self.root)
        self.assertTrue(flow.start_task(h, "Notes", "Write notes", TaskType.FEATURE, Size.M).ok)
        self.assertTrue(flow.start_background(h).ok)
        self.wait_for_team(h)
        task = h.store.require_active()
        self.assertEqual(task.state, State.PLAN_READY, (h.folder(task) / "runner.log").read_text())
        self.assertIn("notes.txt says hello", flow.status(h).message + _plan_text(h))
        self.assertTrue(flow.approve_plan(h).ok)
        self.assertTrue(flow.start_background(h).ok)
        self.wait_for_team(h)
        task = h.store.require_active()
        self.assertEqual(
            task.state, State.REVIEW_READY, (h.folder(task) / "runner.log").read_text()
        )
        self.assertEqual((self.root / "notes.txt").read_text(), "hello\n")
        self.assertTrue(task.latest_receipt("qa")["same_vendor"])
        self.assertEqual(
            task.agents["planner"], {"provider": "claude", "session": "session-planner"}
        )
        report = flow.review_report(h).message
        self.assertIn("Same vendor as the author", report)
        usage = h.ledger.total(task.id)
        self.assertEqual(usage.billable_tokens, 3 * 1500)
        self.assertEqual(json.loads(json.dumps(task.agent_files)), ["notes.txt"])
        self.assertFalse(Path(flow.runner_file(h, task)).exists())
