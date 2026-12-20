"""End-to-end task flows with scripted agents instead of real CLIs."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

from mobile_harness import cli, config
from mobile_harness.config.schema import DEFAULT_PROJECT, deep_merge
from mobile_harness.core import flow, scenario
from mobile_harness.core.ledger import Usage
from mobile_harness.core.locks import pid_alive
from mobile_harness.core.tasks import (
    Limits,
    Size,
    State,
    Task,
    TaskError,
    TaskType,
    check_transition,
)
from mobile_harness.detectors.base import Finding, Severity
from mobile_harness.paths import ProjectPaths
from mobile_harness.platforms import kmp
from mobile_harness.platforms.android import checks as android_checks
from mobile_harness.platforms.android import device as android_device
from mobile_harness.platforms.android import gates as android_gates
from mobile_harness.platforms.ios import checks as ios_checks
from mobile_harness.platforms.ios import device as ios_device
from mobile_harness.platforms.ios import project as ios_project
from mobile_harness.platforms.results import CheckResult, Crash, Problem, SmokeResult
from mobile_harness.providers.base import AgentCall, AgentResult, Provider
from mobile_harness.providers.errors import ErrorKind
from mobile_harness.providers.schemas import validate_json

from .helpers import TempHomeTestCase, git, make_repo

MAIN = "app/src/main/java/com/x/Main.kt"
THEME = "app/src/main/java/com/x/Theme.kt"

PLAN = {
    "status": "plan",
    "questions": [],
    "assumptions": ["Only the settings screen changes."],
    "you_asked": ["A dark mode switch in settings"],
    "steps": [{"n": 1, "text": "Add the theme flag", "files": [THEME], "acs": [1]}],
    "acceptance": [{"id": 1, "text": "The switch changes the theme", "evidence": "test"}],
    "risks": [],
    "suggested_size": "M",
    "blocked_reason": None,
}
QUESTIONS = {
    **PLAN,
    "status": "questions",
    "questions": ["Which screens need dark mode?"],
    "you_asked": [],
    "steps": [],
    "acceptance": [],
}
QA_PASS = {
    "verdict": "PASS",
    "summary": "Looks right.",
    "findings": [],
    "acceptance": [{"id": 1, "status": "verified", "evidence": "ThemeTest covers it"}],
}
QA_FAIL = {
    "verdict": "FAIL",
    "summary": "The switch does nothing.",
    "findings": [
        {
            "severity": "major",
            "file": THEME,
            "line": 1,
            "problem": "Nothing reads the flag",
            "repro": "Open settings and flip the switch",
            "ac": 1,
        }
    ],
    "acceptance": [{"id": 1, "status": "failed", "evidence": "No code reads the flag"}],
}
FAKE_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"  # split so this file does not look like a secret


def edit(*changes: tuple[str, str | None], status: str = "done") -> Callable[[Path], dict]:
    """An implementer turn: write (or delete, with None) files, then report."""

    def apply(root: Path) -> dict[str, Any]:
        for rel, content in changes:
            target = root / rel
            if content is None:
                target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
        return {
            "status": status,
            "summary": "Done.",
            "files_changed": [rel for rel, _ in changes],
            "tests_added": [],
            "could_not": [] if status == "done" else ["the rest"],
            "notes": [],
        }

    return apply


class Team:
    """Scripted answers per role, and a record of every call."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.planner: list[dict[str, Any] | AgentResult] = []
        self.implementer: list[Callable[[Path], dict[str, Any]] | AgentResult] = []
        self.qa: list[dict[str, Any] | AgentResult] = []
        self.tester: list[Callable[[Path], dict[str, Any]] | dict[str, Any] | AgentResult] = []
        self.calls: list[tuple[str, str]] = []
        self.models: list[tuple[str, str, str | None]] = []
        self.prompts: dict[str, list[str]] = {
            "planner": [],
            "implementer": [],
            "qa": [],
            "tester": [],
        }
        self.agent_calls: list[AgentCall] = []

    def answer(self, provider: str, call: AgentCall) -> AgentResult:
        self.agent_calls.append(call)
        self.calls.append((provider, call.role))
        self.models.append((provider, call.role, call.model))
        self.prompts[call.role].append(call.prompt)
        queue = getattr(self, call.role)
        if not queue:
            raise AssertionError(f"no scripted answer left for {call.role}")
        item = queue.pop(0)
        if isinstance(item, AgentResult):
            item.provider = provider
            return item
        data = item(self.root) if callable(item) else item
        problems = validate_json(data, call.schema) if call.schema else []
        if problems:
            raise AssertionError(f"scripted {call.role} answer breaks the schema: {problems}")
        return AgentResult(
            provider,
            ok=True,
            data=data,
            session_id=f"{provider}-session",
            usage=Usage(input_tokens=1000, output_tokens=100),
        )


class FakeProvider(Provider):
    binary = "fake-agent"

    def __init__(self, name: str, vendor: str, team: Team) -> None:
        self.name = name  # type: ignore[misc]
        self.vendor = vendor  # type: ignore[misc]
        self.team = team

    def executable(self) -> str | None:
        return "fake-agent"

    def command(self, call: AgentCall, exe: str) -> tuple[list[str], str | None]:
        raise NotImplementedError

    def parse(self, call: AgentCall, result: Any) -> AgentResult:
        raise NotImplementedError

    def run(self, call: AgentCall) -> AgentResult:
        return self.team.answer(self.name, call)


class FlowTestCase(TempHomeTestCase):
    project_cfg: dict[str, Any] = {}

    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")
        git(self.root, "config", "user.email", "test@example.com")
        git(self.root, "config", "user.name", "Test")
        (self.root / MAIN).parent.mkdir(parents=True)
        (self.root / MAIN).write_text("fun main() {}\n", encoding="utf-8")
        (self.root / "README.md").write_text("# App\n", encoding="utf-8")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "init")
        paths = ProjectPaths(self.root).ensure()
        config.save_project(deep_merge(DEFAULT_PROJECT, self.project_cfg), paths)
        self.team = Team(self.root)
        self.registry = {
            "claude": FakeProvider("claude", "anthropic", self.team),
            "codex": FakeProvider("codex", "openai", self.team),
            "agy": FakeProvider("agy", "google", self.team),
        }

    def harness(self) -> flow.Harness:
        return flow.Harness.open(self.root, registry=self.registry)

    def start(self, size: Size = Size.S, kind: TaskType = TaskType.FEATURE, **kw: Any) -> None:
        result = flow.start_task(self.harness(), "Dark mode", "Add dark mode", kind, size, **kw)
        self.assertTrue(result.ok, result.message)

    def state(self) -> State:
        return self.harness().store.require_active().state

    def roles(self) -> list[str]:
        return [role for _, role in self.team.calls]


class SmallTaskTests(FlowTestCase):
    def test_small_task_reaches_review_and_closes(self) -> None:
        self.start()
        self.team.implementer.append(edit(("README.md", "# My app\n")))
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        h = self.harness()
        task = h.store.require_active()
        self.assertEqual(task.state, State.REVIEW_READY)
        self.assertEqual(task.agent_files, ["README.md"])
        self.assertEqual(self.team.calls, [("agy", "implementer")])
        self.assertIn("task report", result.message)
        self.assertTrue(flow.review_report(h).ok)
        refused = flow.close(h)
        self.assertFalse(refused.ok)
        self.assertIn("tested", refused.message)
        flow.tested(h, "user")
        closed = flow.close(h)
        self.assertTrue(closed.ok, closed.message)
        self.assertIsNone(h.store.active())
        self.assertIn("Dark mode", h.paths.history.read_text(encoding="utf-8"))
        self.assertIn("device test: user", h.paths.history.read_text(encoding="utf-8"))

    def test_failed_checks_go_back_to_the_implementer(self) -> None:
        self.start()
        self.team.implementer.append(edit(("config.txt", f"key={FAKE_KEY}\n")))
        self.team.implementer.append(edit(("config.txt", "key=from-local-config\n")))
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.roles(), ["implementer", "implementer"])
        self.assertIn("[secrets]", self.team.prompts["implementer"][1])
        task = self.harness().store.require_active()
        self.assertEqual(task.state, State.REVIEW_READY)
        self.assertEqual(task.counters["build_fix_attempts"], 1)

    def test_checks_that_keep_failing_stop_then_a_waiver_and_retry_finish(self) -> None:
        self.start()
        for _ in range(4):
            self.team.implementer.append(edit(("config.txt", f"key={FAKE_KEY}\n")))
        result = flow.run_pipeline(self.harness())
        self.assertFalse(result.ok)
        self.assertIn("still fail after 3 fixes", result.message)
        h = self.harness()
        task = h.store.require_active()
        self.assertEqual((task.state, task.blocked_from), (State.BLOCKED, State.CHECKING))
        [finding] = [f for f in h.load_json(task, "findings.json") if f["detector"] == "secrets"]
        self.assertTrue(
            flow.waive(h, f"secrets:{finding['file']}:{finding['line']}", "test key").ok
        )
        self.assertTrue(flow.retry(h).ok)
        self.assertEqual(self.state(), State.CHECKING)
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.state(), State.REVIEW_READY)
        self.assertEqual(self.roles().count("implementer"), 4, "the retry needed no new code")

    def test_dirty_tree_needs_a_decision_and_rollback_keeps_the_users_work(self) -> None:
        (self.root / "README.md").write_text("# App, edited by me\n", encoding="utf-8")
        h = self.harness()
        asked = flow.start_task(h, "Fix", "Fix it", TaskType.BUGFIX, Size.S)
        self.assertFalse(asked.ok)
        self.assertEqual(asked.data["dirty"], ["README.md"])
        self.assertIsNone(h.store.active(), "nothing starts until the user decides")
        self.start(on_dirty="continue")
        self.team.implementer.append(
            edit((MAIN, "fun main() { println() }\n"), ("app/src/main/java/com/x/New.kt", "x\n"))
        )
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        preview = flow.rollback(self.harness(), dry_run=True)
        self.assertIn("Would restore 1 file(s) and would delete 1 new file(s)", preview.message)
        self.assertEqual(self.state(), State.REVIEW_READY, "a dry run changes nothing")
        done = flow.rollback(self.harness())
        self.assertTrue(done.ok, done.message)
        self.assertEqual((self.root / MAIN).read_text(encoding="utf-8"), "fun main() {}\n")
        self.assertFalse((self.root / "app/src/main/java/com/x/New.kt").exists())
        self.assertEqual(
            (self.root / "README.md").read_text(encoding="utf-8"), "# App, edited by me\n"
        )
        self.assertIsNone(self.harness().store.active())

    def test_commit_follows_the_policy_and_takes_only_the_agents_files(self) -> None:
        (self.root / "README.md").write_text("# App, edited by me\n", encoding="utf-8")
        self.start(on_dirty="continue")
        self.team.implementer.append(edit((MAIN, "fun main() { println() }\n")))
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        h = self.harness()
        flow.tested(h, "user")
        refused = flow.close(h, commit_message="Print on start")
        self.assertFalse(refused.ok)
        self.assertIn("on their responsibility", refused.message)
        closed = flow.close(h, commit_message="Print on start", on_my_responsibility=True)
        self.assertTrue(closed.ok, closed.message)
        self.assertIn("Committed", closed.message)
        self.assertEqual(git(self.root, "show", "--name-only", "--format=", "HEAD"), MAIN)
        self.assertIn("README.md", git(self.root, "status", "--porcelain"))
        [task] = h.store.finished()
        self.assertEqual(
            [d["what"] for d in task.decisions],
            ["continue_on_top", "device_test", "commit_override", "commit"],
        )

    def test_an_agent_error_stops_the_task_and_retry_resumes_it(self) -> None:
        self.start()
        self.team.implementer.append(
            AgentResult("x", ok=False, error=ErrorKind.UNKNOWN, error_message="crashed")
        )
        result = flow.run_pipeline(self.harness())
        self.assertFalse(result.ok)
        self.assertIn("No provider could run this step", result.message)
        self.assertEqual(self.state(), State.BLOCKED)
        status = flow.status(self.harness())
        self.assertIn("task retry", status.message)
        self.assertTrue(flow.retry(self.harness()).ok)
        self.team.implementer.append(edit(("README.md", "# My app\n")))
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertIn(flow.CONTINUE_NOTE, self.team.prompts["implementer"][-1])


class MediumTaskTests(FlowTestCase):
    def plan_and_approve(self) -> None:
        self.start(Size.M)
        self.team.planner.append(PLAN)
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.state(), State.PLAN_READY)
        self.assertTrue(flow.approve_plan(self.harness()).ok)

    def test_questions_plan_approval_and_cross_vendor_review(self) -> None:
        self.start(Size.M)
        self.team.planner.append(QUESTIONS)
        result = flow.run_pipeline(self.harness())
        self.assertIn("Which screens need dark mode?", result.message)
        self.assertEqual(self.state(), State.AWAITING_ANSWERS)
        self.assertFalse(flow.approve_plan(self.harness()).ok, "no plan to approve yet")
        self.assertTrue(flow.answer(self.harness(), "Only settings").ok)
        self.team.planner.append(PLAN)
        result = flow.run_pipeline(self.harness())
        self.assertEqual(self.state(), State.PLAN_READY)
        self.assertIn("Only settings", self.team.prompts["planner"][-1])
        self.assertIn("The switch changes the theme", result.message)
        self.assertIn("task show plan", result.message)
        with self.assertRaises(TaskError):
            flow.implement_step(self.harness())
        self.assertTrue(flow.approve_plan(self.harness()).ok)
        self.team.implementer.append(edit((THEME, "val dark = true\n")))
        self.team.qa.append(QA_PASS)
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.state(), State.REVIEW_READY)
        self.assertEqual(
            self.team.calls,
            [
                ("claude", "planner"),
                ("claude", "planner"),
                ("agy", "implementer"),
                ("codex", "qa"),
            ],
        )
        self.assertIn(THEME, self.team.prompts["qa"][0])
        self.assertNotIn("Add dark mode", self.team.prompts["qa"][0], "QA is blind to the chat")
        task = self.harness().store.require_active()
        self.assertFalse(task.latest_receipt("qa")["same_vendor"])
        report = flow.review_report(self.harness()).message
        self.assertIn("AC1", report)

    def test_plan_gaps_are_sent_back_once(self) -> None:
        self.start(Size.M)
        gap = {
            **PLAN,
            "acceptance": [*PLAN["acceptance"], {"id": 2, "text": "x", "evidence": "test"}],
        }
        self.team.planner += [gap, PLAN]
        flow.run_pipeline(self.harness())
        self.assertEqual(self.state(), State.PLAN_READY)
        self.assertIn("AC2 is not covered", self.team.prompts["planner"][1])
        task = self.harness().store.require_active()
        self.assertEqual(task.latest_receipt("plan_check")["status"], "PASS")

    def test_qa_failures_loop_then_stop_and_the_user_can_waive(self) -> None:
        self.plan_and_approve()
        for n in range(3):
            self.team.implementer.append(edit((THEME, f"val dark = {n}\n")))
            self.team.qa.append(QA_FAIL)
        result = flow.run_pipeline(self.harness())
        self.assertFalse(result.ok)
        self.assertIn("QA failed 3 times", result.message)
        self.assertEqual(self.roles()[1:], ["implementer", "qa"] * 3)
        self.assertIn("Nothing reads the flag", self.team.prompts["implementer"][1])
        h = self.harness()
        self.assertEqual(h.store.require_active().blocked_from, State.QA_FAILED)
        self.assertTrue(flow.waive(h, "qa", "Known issue, we fix it next sprint").ok)
        self.assertEqual(self.state(), State.REVIEW_READY)
        flow.tested(self.harness(), "not_tested")
        self.assertTrue(flow.close(self.harness()).ok)

    def test_budget_stop_add_budget_and_retry(self) -> None:
        h = self.harness()
        cfg = config.load_project(h.paths)
        cfg["budget"] = {"enabled": True, "M": 1}
        config.save_project(cfg, h.paths)
        self.plan_and_approve()
        result = flow.run_pipeline(self.harness())
        self.assertFalse(result.ok)
        self.assertIn("budget", result.message)
        self.assertEqual(self.state(), State.BLOCKED)
        self.assertTrue(flow.add_budget(self.harness(), 100_000).ok)
        self.assertTrue(flow.retry(self.harness()).ok)
        self.team.implementer.append(edit((THEME, "val dark = true\n")))
        self.team.qa.append(QA_PASS)
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)

    def test_budget_disabled_by_default_and_per_agent_spend_breakdown(self) -> None:
        h = self.harness()
        cfg = config.load_project(h.paths)
        # Even with a tiny M token number saved in config, enforcement is off by default.
        cfg["budget"] = {"M": 1}
        config.save_project(cfg, h.paths)
        self.plan_and_approve()
        self.team.implementer.append(edit((THEME, "val dark = true\n")))
        self.team.qa.append(QA_PASS)
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.state(), State.REVIEW_READY)

        rep = flow.review_report(self.harness()).message
        self.assertIn("Spent by agent:", rep)
        self.assertIn("- planner (claude,", rep)
        self.assertIn("- implementer (agy,", rep)
        self.assertIn("- qa (codex,", rep)

        st = flow.status(self.harness()).message
        self.assertIn("Spent by agent:", st)
        self.assertIn("- planner (claude,", st)

    def test_change_request_after_review_goes_back_to_the_team(self) -> None:
        self.plan_and_approve()
        self.team.implementer.append(edit((THEME, "val dark = true\n")))
        self.team.qa.append(QA_PASS)
        flow.run_pipeline(self.harness())
        self.assertTrue(flow.request_change(self.harness(), "Make it follow the system").ok)
        self.team.implementer.append(edit((THEME, "val dark = isSystemDark()\n")))
        self.team.qa.append(QA_PASS)
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        self.assertIn("Make it follow the system", self.team.prompts["implementer"][-1])
        self.assertEqual(self.roles()[-2:], ["implementer", "qa"], "the change is reviewed too")

    def test_review_task_reviews_local_changes_without_editing(self) -> None:
        h = self.harness()
        nothing = flow.start_task(h, "Review", "Review", TaskType.REVIEW, Size.S)
        self.assertFalse(nothing.ok)
        self.assertIn("Nothing to review", nothing.message)
        (self.root / MAIN).write_text("fun main() { crash() }\n", encoding="utf-8")
        self.start(kind=TaskType.REVIEW)
        self.team.qa.append(QA_FAIL)
        result = flow.run_pipeline(self.harness())
        self.assertEqual(self.state(), State.REVIEW_READY, "a review ends with its findings")
        self.assertIn("FAIL", result.message)
        self.assertIn("crash()", self.team.prompts["qa"][0])
        self.assertEqual(self.roles(), ["qa"])
        self.assertTrue(flow.close(self.harness()).ok, "a review needs no device test")


class RunnerTests(FlowTestCase):
    def test_status_hints(self) -> None:
        self.start(Size.M)
        self.assertIn("task run --background", flow.status(self.harness()).message)
        self.team.planner.append(PLAN)
        flow.run_pipeline(self.harness())
        self.assertIn("approve", flow.status(self.harness()).message)

    def test_one_runner_at_a_time_and_cancel_stops_it(self) -> None:
        self.start()
        h = self.harness()
        task = h.store.require_active()
        options: dict[str, Any] = {}
        if sys.platform == "win32":
            options["creationflags"] = 0x00000200  # a new process group
        else:
            options["start_new_session"] = True
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **options)
        reaper = threading.Thread(target=child.wait, daemon=True)
        reaper.start()
        try:
            flow.runner_file(h, task).write_text(json.dumps({"pid": child.pid}))
            self.assertTrue(flow.runner_alive(h, task))
            self.assertFalse(flow.claim_runner(h, task))
            self.assertIn("already working", flow.run_pipeline(h).message)
            self.assertIn("the team is working", flow.status(h).message)
            self.assertTrue(flow.cancel(h).ok)
            reaper.join(timeout=15)
            deadline = time.monotonic() + 10
            while pid_alive(child.pid) and time.monotonic() < deadline:
                time.sleep(0.2)
            self.assertFalse(pid_alive(child.pid))
            self.assertIsNone(h.store.active())
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()

    def test_a_dead_runner_is_reported(self) -> None:
        self.start()
        h = self.harness()
        task = h.store.require_active()
        h.move(task, State.IMPLEMENTING)
        flow.runner_file(h, task).write_text(json.dumps({"pid": 999_999_999}))
        message = flow.status(h).message
        self.assertIn("stopped before it finished", message)
        self.assertTrue(flow.claim_runner(h, task), "a dead runner's claim can be taken")
        flow.release_runner(h, task)
        self.assertFalse(flow.runner_file(h, task).exists())


class PlanCheckTests(FlowTestCase):
    def test_plan_problems(self) -> None:
        self.assertEqual(flow.plan_problems(PLAN), [])
        broken = {**PLAN, "steps": [{"n": 1, "text": "x", "files": [], "acs": [7]}]}
        problems = flow.plan_problems(broken)
        self.assertIn("Step 1 points to unknown criteria [7].", problems)
        self.assertIn("AC1 is not covered by any step.", problems)
        self.assertIn(
            "you_asked is empty: restate the user's request as bullets.",
            flow.plan_problems({**PLAN, "you_asked": []}),
        )


class ArchitectureTests(FlowTestCase):
    project_cfg = {"project": {"platforms": ["android"]}, "architecture": {"android": "mvi"}}

    def test_every_role_gets_the_chosen_architecture(self) -> None:
        git(self.root, "commit", "-q", "--allow-empty", "-m", "feat(home): list")
        git(self.root, "commit", "-q", "--allow-empty", "-m", "fix(home): crash")
        self.start(Size.M)
        self.team.planner.append(PLAN)
        flow.run_pipeline(self.harness())
        self.assertTrue(flow.approve_plan(self.harness()).ok)
        self.team.implementer.append(edit((THEME, "val dark = true\n")))
        self.team.qa.append(QA_PASS)
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        for role in ("planner", "implementer"):
            prompt = self.team.prompts[role][0]
            self.assertIn("## Architecture for new code", prompt, role)
            self.assertIn("### Android: MVI-flavored MVVM", prompt, role)
        qa = self.team.prompts["qa"][0]
        self.assertIn("onIntent", qa)
        self.assertIn("New code that breaks the architecture above is a finding", qa)
        pack = flow.review_report(self.harness()).message
        self.assertIn("Suggested commit message (the project's style): feat: dark mode", pack)

    def test_without_a_choice_qa_is_told_to_follow_existing_code(self) -> None:
        paths = ProjectPaths(self.root)
        config.save_project(deep_merge(DEFAULT_PROJECT, {}), paths)
        h = self.harness()
        self.assertEqual(h.architecture(), "")
        self.assertNotIn("Architecture for new code", h.project_rules())
        self.start(Size.M)
        self.team.planner.append(PLAN)
        flow.run_pipeline(self.harness())
        self.assertTrue(flow.approve_plan(self.harness()).ok)
        self.team.implementer.append(edit((THEME, "val dark = true\n")))
        self.team.qa.append(QA_PASS)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertIn("Not chosen for this project", self.team.prompts["qa"][0])
        pack = flow.review_report(self.harness()).message
        self.assertIn("Suggested commit message (the project's style): Dark mode", pack)


class ModelChoiceTests(FlowTestCase):
    project_cfg = {
        "allowed_models": {"claude": ["sonnet", "opus"], "codex": ["gpt-6.2-sol"]},
        "models": {"agy": {"implementer": {"S": "gemini-4-neon-medium"}}},
    }

    def test_the_default_model_comes_from_the_config(self) -> None:
        self.start()
        self.team.implementer.append(edit(("README.md", "# My app\n")))
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertEqual(self.team.models, [("agy", "implementer", "gemini-4-neon-medium")])

    def test_a_model_from_the_allowed_list_moves_the_role_to_its_provider(self) -> None:
        self.start()
        h = self.harness()
        chosen = flow.choose_model(h, "implementer", "opus", "a tricky race condition")
        self.assertTrue(chosen.ok, chosen.message)
        self.assertIn("claude opus", chosen.message)
        self.team.implementer.append(edit(("README.md", "# My app\n")))
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertEqual(self.team.models, [("claude", "implementer", "opus")])
        task = self.harness().store.require_active()
        self.assertEqual(task.models["implementer"]["by"], "lead")
        decision = [d for d in task.decisions if d["what"] == "model"][-1]
        self.assertEqual(decision["reason"], "a tricky race condition")
        pack = flow.review_report(self.harness()).message
        self.assertIn("implementer claude opus (a tricky race condition)", pack)

    def test_a_model_outside_the_list_needs_the_user(self) -> None:
        self.start()
        h = self.harness()
        refused = flow.choose_model(h, "implementer", "claude:haiku", "it is a tiny change")
        self.assertFalse(refused.ok)
        self.assertIn("not in the user's allowed claude models (sonnet, opus)", refused.message)
        self.assertIn("--user-choice", refused.message)
        unknown = flow.choose_model(h, "planner", "mystery-model", "why not")
        self.assertFalse(unknown.ok)
        self.assertIn("<provider>:<model>", unknown.message)
        allowed = flow.choose_model(
            h, "implementer", "claude:haiku", "the user asked for it", user_choice=True
        )
        self.assertTrue(allowed.ok, allowed.message)
        task = self.harness().store.require_active()
        self.assertEqual(task.models["implementer"]["by"], "user")
        self.assertFalse(flow.choose_model(h, "lead", "opus", "x").ok)
        self.assertFalse(flow.choose_model(h, "qa", "opus", "  ").ok)
        back = flow.choose_model(self.harness(), "implementer", "default", "back to normal")
        self.assertTrue(back.ok)
        self.assertNotIn("implementer", self.harness().store.require_active().models)

    def test_a_same_vendor_reviewer_is_still_kept_second(self) -> None:
        self.start(Size.M)
        self.team.planner.append(PLAN)
        flow.run_pipeline(self.harness())
        self.assertTrue(flow.approve_plan(self.harness()).ok)
        h = self.harness()
        self.assertTrue(flow.choose_model(h, "implementer", "sonnet", "well scoped").ok)
        note = flow.choose_model(self.harness(), "qa", "opus", "deep review")
        self.assertIn("another vendor still reviews first", note.message)
        self.team.implementer.append(edit((THEME, "val dark = true\n")))
        self.team.qa.append(QA_PASS)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertIn(("claude", "implementer", "sonnet"), self.team.models)
        qa_runs = [m for m in self.team.models if m[1] == "qa"]
        self.assertEqual(qa_runs[0][0], "codex", "the reviewer's vendor differs from the author")


class OutsideEditTests(FlowTestCase):
    def implement_then_check(self) -> None:
        """Run the Implementer, then stop before the checks, as a busy machine would."""
        self.start()
        self.team.implementer.append(edit((MAIN, "fun main() { println() }\n")))
        result = flow.implement_step(self.harness())
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.state(), State.CHECKING)

    def test_edits_between_steps_stop_the_team_until_the_user_decides(self) -> None:
        self.implement_then_check()
        (self.root / "README.md").write_text("# App, my words\n", encoding="utf-8")
        result = flow.run_pipeline(self.harness())
        self.assertFalse(result.ok)
        self.assertIn(flow.EDITS_STOP, result.message)
        self.assertIn("README.md", result.message)
        task = self.harness().store.require_active()
        self.assertEqual((task.state, task.blocked_from), (State.BLOCKED, State.CHECKING))
        status = flow.status(self.harness()).message
        self.assertIn("task include-edits", status)
        self.assertIn(flow.REMINDER, status)
        kept = flow.include_edits(self.harness())
        self.assertTrue(kept.ok, kept.message)
        self.assertEqual(self.state(), State.CHECKING)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        h = self.harness()
        task = h.store.require_active()
        self.assertEqual(task.state, State.REVIEW_READY)
        self.assertEqual(task.user_files, ["README.md"])
        self.assertEqual(task.agent_files, [MAIN])
        pack = flow.review_report(h).message
        self.assertIn("Your own edits in this task (checked and reviewed too): README.md", pack)
        done = flow.rollback(self.harness())
        self.assertTrue(done.ok, done.message)
        self.assertEqual((self.root / MAIN).read_text(encoding="utf-8"), "fun main() {}\n")
        self.assertEqual(
            (self.root / "README.md").read_text(encoding="utf-8"),
            "# App, my words\n",
            "a rollback never undoes the user's own edits",
        )

    def test_undone_edits_let_the_task_go_on(self) -> None:
        self.implement_then_check()
        (self.root / "README.md").write_text("# oops\n", encoding="utf-8")
        self.assertFalse(flow.run_pipeline(self.harness()).ok)
        (self.root / "README.md").write_text("# App\n", encoding="utf-8")
        self.assertIn("No files changed", flow.include_edits(self.harness()).message)
        self.assertTrue(flow.retry(self.harness()).ok)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertEqual(self.harness().store.require_active().user_files, [])

    def test_edits_before_any_agent_work_become_the_starting_point(self) -> None:
        self.start(Size.M)
        self.team.planner.append(PLAN)
        flow.run_pipeline(self.harness())
        self.assertTrue(flow.approve_plan(self.harness()).ok)
        (self.root / "README.md").write_text("# App, while you planned\n", encoding="utf-8")
        stopped = flow.run_pipeline(self.harness())
        self.assertFalse(stopped.ok)
        self.assertEqual(self.harness().store.require_active().blocked_from, State.APPROVED)
        before = self.harness().store.require_active().base_tree
        self.assertTrue(flow.include_edits(self.harness()).ok)
        task = self.harness().store.require_active()
        self.assertNotEqual(task.base_tree, before)
        self.assertEqual(task.user_files, [], "they are the starting point, not part of the change")
        self.assertEqual(task.state, State.IMPLEMENTING)
        self.team.implementer.append(edit((THEME, "val dark = true\n")))
        self.team.qa.append(QA_PASS)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertNotIn("README.md", self.harness().store.require_active().agent_files)

    def test_edits_after_the_review_are_checked_and_reviewed_again(self) -> None:
        self.start(Size.M)
        self.team.planner.append(PLAN)
        flow.run_pipeline(self.harness())
        self.assertTrue(flow.approve_plan(self.harness()).ok)
        self.team.implementer.append(edit((THEME, "val dark = true\n")))
        self.team.qa.append(QA_PASS)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        flow.tested(self.harness(), "user")
        (self.root / THEME).write_text("val dark = false\n", encoding="utf-8")
        pack = flow.review_report(self.harness()).message
        self.assertIn("files changed after this review", pack)
        self.assertIn("mobile-harness task include-edits", pack)
        self.assertTrue(flow.include_edits(self.harness()).ok)
        task = self.harness().store.require_active()
        self.assertEqual(task.state, State.CHECKING)
        self.assertIsNone(task.verified_by, "the change differs now: test it again")
        self.team.qa.append(QA_PASS)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertEqual(self.roles().count("qa"), 2)
        self.assertEqual(self.state(), State.REVIEW_READY)
        refused = flow.include_edits(self.harness())
        self.assertFalse(refused.ok)

    def test_a_running_task_does_not_take_edits_mid_step(self) -> None:
        self.implement_then_check()
        (self.root / "README.md").write_text("# mid-step\n", encoding="utf-8")
        refused = flow.include_edits(self.harness())
        self.assertFalse(refused.ok)
        self.assertIn("stops before the next step", refused.message)


ANDROID_APP = """
plugins {
    id("com.android.application")
    kotlin("android")
    id("io.github.takahirom.roborazzi")
}
"""
OLD_STYLE = "1 style problem(s) in files this change did not touch. Not sent to the agents."
CRASH = android_device.Crash(
    "com.x",
    "java.lang.IllegalStateException: boom",
    "com.x.Main.main(Main.kt:1)",
    [
        "FATAL EXCEPTION: main",
        "java.lang.IllegalStateException: boom",
        "at com.x.Main.main(Main.kt:1)",
    ],
)


class AndroidExtrasTests(FlowTestCase):
    """Screenshots, the smoke launch and crash capture, with the device and Gradle faked."""

    project_cfg = {
        "project": {"platforms": ["android"]},
        "device": {"smoke_launch": True, "crash_capture": True},
    }

    def setUp(self) -> None:
        super().setUp()
        (self.root / "settings.gradle.kts").write_text('include(":app")\n', encoding="utf-8")
        (self.root / "app/build.gradle.kts").write_text(ANDROID_APP, encoding="utf-8")
        git(self.root, "add", "settings.gradle.kts", "app/build.gradle.kts")
        git(self.root, "commit", "-q", "-m", "gradle")

        def passed(root: Path, plan: Any, **_: Any) -> android_checks.CheckResult:
            return android_checks.CheckResult("PASS", plan, [], 0.1, notes=[OLD_STYLE])

        smoke = [
            android_device.SmokeResult(
                "FAIL", f"The app crashed on launch on Pixel 8: {CRASH.short()}", CRASH
            ),
            android_device.SmokeResult(
                "PASS", "The app opened on Pixel 8 and ran 8 s without a crash."
            ),
        ]
        shots = android_gates.ScreenshotResult(
            "DIFFERENT",
            ["app/build/outputs/roborazzi"],
            "Screenshots differ in :app. Look at the images in app/build/outputs/roborazzi.",
        )
        point = {"serial": "emulator-5554", "device": "Pixel 8", "since": 100.0, "app_id": "com.x"}
        self.point = point
        self.crashes: list[android_device.Crash] = [CRASH]
        for target, name, kwargs in (
            (android_checks, "run_checks", {"side_effect": passed}),
            (android_device, "smoke_launch", {"side_effect": smoke}),
            (android_gates, "verify_screenshots", {"return_value": shots}),
            (android_device, "capture_point", {"return_value": point}),
            (android_device, "captured_crashes", {"side_effect": lambda *_: self.crashes}),
        ):
            patcher = mock.patch.object(target, name, **kwargs)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def test_a_crash_on_launch_goes_back_to_the_implementer(self) -> None:
        self.start()
        self.team.implementer.append(edit((MAIN, "fun main() { start() }\n")))
        self.team.implementer.append(edit((MAIN, "fun main() { safeStart() }\n")))
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.roles(), ["implementer", "implementer"])
        fix = self.team.prompts["implementer"][1]
        self.assertIn("[crash] The app crashed on launch on Pixel 8", fix)
        self.assertIn("at com.x.Main.main(Main.kt:1)", fix)
        h = self.harness()
        task = h.store.require_active()
        self.assertEqual(task.state, State.REVIEW_READY)
        checks = task.latest_receipt("checks")
        assert checks is not None
        self.assertEqual(checks["status"], "PASS", "a screenshot difference is shown, not enforced")
        self.assertEqual(checks["smoke"]["status"], "PASS")
        self.assertEqual(checks["screenshots"]["status"], "DIFFERENT")
        self.assertEqual(checks["notes"], [OLD_STYLE])
        tasks = self.verify_screenshots.call_args.args[1]
        self.assertEqual(tasks, {":app:verifyRoborazziDebug": "app/build/outputs/roborazzi"})
        self.assertEqual(
            h.load_json(task, "crash-capture.json"), [{"platform": "android", **self.point}]
        )

        pack = flow.review_report(h).message
        self.assertIn("- Screenshots differ in :app.", pack)
        self.assertIn("- The app opened on Pixel 8 and ran 8 s without a crash.", pack)
        self.assertIn(f"- Note: {OLD_STYLE}", pack)
        self.assertIn("Crashes on the device since the change was ready: 1", pack)
        self.assertIn(f"- {CRASH.short()}", pack)

        tested = flow.tested(h, "user")
        self.assertIn(
            f"The app crashed 1 time(s) while you tested: {CRASH.short()}", tested.message
        )
        self.assertTrue((h.folder(task) / "crashes.json").exists())
        h.save_json(task, "crash-capture.json", self.point)  # saved by an older version
        self.assertEqual(h.captured_crashes(task), [CRASH])

    def test_no_crash_while_the_user_tested(self) -> None:
        self.crashes = []
        self.smoke_launch.side_effect = None
        self.smoke_launch.return_value = android_device.SmokeResult(
            "SKIPPED", "Smoke launch skipped: no device or emulator is connected."
        )
        self.start()
        self.team.implementer.append(edit(("README.md", "# My app\n")))
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.verify_screenshots.assert_not_called()  # no UI files changed
        h = self.harness()
        self.assertTrue(flow.tested(h, "user").message.endswith("No crashes while you tested."))
        self.assertIn("Smoke launch skipped", flow.review_report(h).message)
        refused = flow.tested(h, "agent")
        self.assertFalse(refused.ok, "an agent tested it only if its device test passed")
        self.assertIn("No agent device test passed on this exact change", refused.message)


class IosFlowTests(FlowTestCase):
    """The iOS checks and detectors inside a task, with xcodebuild faked."""

    project_cfg: dict[str, Any] = {"project": {"platforms": ["ios"]}}

    def setUp(self) -> None:
        super().setUp()
        from .ios_fixtures import classic_shop

        classic_shop(self.root)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "shop")
        self.results: list[str] = []

        def fake_check(root: Path, changed: list[str], cfg: dict, **_: Any) -> CheckResult:
            plan = ios_checks.plan_checks(ios_project.load(root), changed)  # type: ignore[arg-type]
            status = self.results.pop(0) if self.results else "PASS"
            problems = (
                [Problem("compile", "Cannot find 'total' in scope", "Shop/Cart/CartView.swift", 12)]
                if status == "FAIL"
                else []
            )
            return CheckResult(status, plan, problems, 0.1, unit="steps")

        patcher = mock.patch.object(ios_checks, "check", side_effect=fake_check)
        self.check = patcher.start()
        self.addCleanup(patcher.stop)

    def test_xcode_problems_go_back_to_the_implementer(self) -> None:
        self.results = ["FAIL", "PASS"]
        self.start()
        cart = "Shop/Cart/CartView.swift"
        self.team.implementer.append(edit((cart, "struct CartView { let x = total }\n")))
        self.team.implementer.append(edit((cart, "struct CartView { let x = 1 }\n")))
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        fix = self.team.prompts["implementer"][1]
        self.assertIn("[compile] Shop/Cart/CartView.swift:12 Cannot find 'total' in scope", fix)
        task = self.harness().store.require_active()
        checks = task.latest_receipt("checks")
        assert checks is not None
        self.assertEqual(checks["builds"], {"iOS": "PASS"})
        self.assertEqual(checks["tasks"], ["xcodebuild test -scheme Shop", "test ShopTests"])

    def test_a_new_file_outside_every_target_is_sent_back(self) -> None:
        self.start()
        row, cart = "Shop/Cart/CartRow.swift", "Shop/Cart/CartView.swift"
        self.team.implementer.append(edit((row, "struct CartRow {}\n")))
        self.team.implementer.append(edit((row, None), (cart, "struct CartRow {}\n")))
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        fix = self.team.prompts["implementer"][1]
        self.assertIn("No target builds this new file", fix)
        self.assertIn("could_not", fix)


IOS_CRASH = Crash(
    "Shop",
    "Fatal error: Unexpectedly found nil while unwrapping an Optional value",
    "CartModel.total.getter (CartModel.swift:42)",
    ["Process: Shop", "Exception: EXC_BREAKPOINT (SIGTRAP)"],
)


class IosDeviceFlowTests(FlowTestCase):
    """The iOS smoke launch and crash capture inside a task, with the simulator faked."""

    project_cfg: dict[str, Any] = {
        "project": {"platforms": ["ios"]},
        "device": {"smoke_launch": True, "crash_capture": True},
    }

    def setUp(self) -> None:
        super().setUp()
        from .ios_fixtures import classic_shop

        classic_shop(self.root)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "shop")

        def passed(root: Path, changed: list[str], cfg: dict, **_: Any) -> CheckResult:
            plan = ios_checks.plan_checks(ios_project.load(root), changed)  # type: ignore[arg-type]
            return CheckResult("PASS", plan, [], 0.1, unit="steps")

        smoke = [
            SmokeResult(
                "FAIL",
                f"The app crashed on launch on iPhone 17 (iOS 26.0): {IOS_CRASH.short()}",
                IOS_CRASH,
            ),
            SmokeResult("PASS", "The app opened on iPhone 17 (iOS 26.0) and ran 8 s."),
        ]
        self.point = {"device": "iOS simulators on this Mac", "since": 100.0, "app_id": "com.x"}
        for target, name, kwargs in (
            (ios_checks, "check", {"side_effect": passed}),
            (ios_device, "smoke_launch", {"side_effect": smoke}),
            (ios_device, "capture_point", {"return_value": self.point}),
            (ios_device, "captured_crashes", {"return_value": [IOS_CRASH]}),
        ):
            patcher = mock.patch.object(target, name, **kwargs)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def test_a_crash_on_launch_goes_back_and_crashes_are_captured(self) -> None:
        self.start()
        cart = "Shop/Cart/CartView.swift"
        self.team.implementer.append(edit((cart, "struct CartView { let x = total! }\n")))
        self.team.implementer.append(edit((cart, "struct CartView { let x = total ?? 0 }\n")))
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        fix = self.team.prompts["implementer"][1]
        self.assertIn("[crash] The app crashed on launch on iPhone 17 (iOS 26.0)", fix)
        self.assertIn("Exception: EXC_BREAKPOINT (SIGTRAP)", fix)
        plan = self.smoke_launch.call_args.args[1]
        self.assertEqual(plan.scheme, "Shop", "the smoke launch builds the checks' scheme")
        h = self.harness()
        task = h.store.require_active()
        checks = task.latest_receipt("checks")
        assert checks is not None
        self.assertEqual(checks["smoke"]["status"], "PASS")
        self.assertEqual(
            h.load_json(task, "crash-capture.json"), [{"platform": "ios", **self.point}]
        )
        pack = flow.review_report(h).message
        self.assertIn("Crashes on the device since the change was ready: 1", pack)
        self.assertIn(f"- {IOS_CRASH.short()}", pack)
        tested = flow.tested(h, "user")
        self.assertIn(f"while you tested: {IOS_CRASH.short()}", tested.message)

    def test_both_platforms_share_one_smoke_entry(self) -> None:
        details: dict[str, Any] = {}
        problems: list[str] = []
        flow._add_smoke(details, problems, SmokeResult("PASS", "Opened on Pixel 8."))
        flow._add_smoke(details, problems, SmokeResult("FAIL", "Crashed on iPhone 17.", IOS_CRASH))
        self.assertEqual(
            details["smoke"],
            {"status": "FAIL", "message": "Opened on Pixel 8.\nCrashed on iPhone 17."},
        )
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith("[crash] Crashed on iPhone 17.\nProcess: Shop"))
        skipped: dict[str, Any] = {}
        flow._add_smoke(skipped, [], SmokeResult("SKIPPED", "No device."))
        flow._add_smoke(skipped, [], SmokeResult("PASS", "Opened."))
        self.assertEqual(skipped["smoke"]["status"], "PASS")


class KmpFlowTests(FlowTestCase):
    """Shared Kotlin code inside a task: expect/actual, and the iOS app builds again."""

    project_cfg: dict[str, Any] = {"project": {"platforms": ["android", "ios", "kmp"]}}

    def setUp(self) -> None:
        super().setUp()
        from .ios_fixtures import CLASSIC, classic_shop
        from .test_kmp import kmp_repo

        kmp_repo(self.root)
        app = classic_shop(self.root / "iosApp")
        script = "/* Run Script: ./gradlew :shared:embedAndSignAppleFrameworkForXcode */"
        (app / "Shop.xcodeproj/project.pbxproj").write_text(
            CLASSIC.replace("// !$*UTF8*$!", f"// !$*UTF8*$!\n{script}", 1), encoding="utf-8"
        )
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "kmp")

        def passed(root: Path, plan: Any, **_: Any) -> CheckResult:
            return CheckResult("PASS", plan, [], 0.1)

        def ios_passed(root: Path, changed: list[str], cfg: dict, **_: Any) -> CheckResult:
            return CheckResult("PASS", ios_checks.IosPlan("Shop", "", build=True), [], 0.1)

        for target, name, kwargs in (
            (android_checks, "run_checks", {"side_effect": passed}),
            (ios_checks, "check", {"side_effect": ios_passed}),
            (kmp.Host, "here", {"return_value": kmp.Host(mac=False, arm=False)}),
        ):
            patcher = mock.patch.object(target, name, **kwargs)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def test_a_missing_actual_goes_back_and_the_ios_app_builds(self) -> None:
        self.start()
        common = "shared/src/commonMain/kotlin/Platform.kt"
        android = "shared/src/androidMain/kotlin/Platform.android.kt"
        self.team.implementer.append(
            edit(
                (common, "expect fun platformName(): String\n"),
                (android, 'actual fun platformName(): String = "Android"\n'),
            )
        )
        self.team.implementer.append(
            edit(
                ("shared/src/iosMain/kotlin/Name.ios.kt", 'actual fun platformName() = "iOS"\n'),
                ("shared/src/desktopMain/kotlin/Name.kt", 'actual fun platformName() = "JVM"\n'),
            )
        )
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        fix = self.team.prompts["implementer"][1]
        self.assertIn(
            "[kmp] shared/src/commonMain/kotlin/Platform.kt:1: `expect` platformName has no "
            "`actual` for: iosX64, iosArm64, iosSimulatorArm64, desktop.",
            fix,
        )
        self.assertTrue(self.check.call_args.kwargs["shared"], "the Xcode app builds again")
        task = self.harness().store.require_active()
        checks = task.latest_receipt("checks")
        assert checks is not None
        self.assertEqual(checks["builds"], {"Gradle": "PASS", "iOS": "PASS"})
        self.assertTrue(checks["not_built"][0].startswith("Apple targets were not compiled"))


class EfficiencyTests(FlowTestCase):
    def test_balanced_isolates_mcp_and_uses_delta_resume(self) -> None:
        self.start(Size.M)
        self.team.planner.append(QUESTIONS)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertTrue(flow.answer(self.harness(), "Only settings").ok)
        self.team.planner.append(PLAN)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertTrue(flow.approve_plan(self.harness()).ok)
        self.team.implementer.append(edit(("config.txt", f"key={FAKE_KEY}\n")))
        self.team.implementer.append(edit(("config.txt", "key=from-local-config\n")))
        self.team.qa.append(QA_PASS)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)

        # Planner (no external link), Implementer, and QA all skip MCP schemas.
        for call in self.team.agent_calls:
            self.assertTrue(call.disable_mcp, call.role)
            self.assertEqual(call.effort, "medium", call.role)

        # Resumed Planner and Implementer turns send compact delta prompts instead of full ones.
        self.assertNotIn("# You are the Planner", self.team.prompts["planner"][1])
        self.assertIn("Only settings", self.team.prompts["planner"][1])
        self.assertNotIn("# You are the Implementer", self.team.prompts["implementer"][1])
        self.assertIn("[secrets]", self.team.prompts["implementer"][1])

    def test_planner_keeps_mcp_when_request_references_external_link(self) -> None:
        res = flow.start_task(
            self.harness(),
            "Match Figma",
            "Implement screen from https://figma.com/file/abc",
            TaskType.FEATURE,
            Size.M,
        )
        self.assertTrue(res.ok, res.message)
        self.team.planner.append(PLAN)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertFalse(self.team.agent_calls[0].disable_mcp)

    def fast_mode(self) -> None:
        h = self.harness()
        cfg = config.load_project(h.paths)
        cfg["efficiency"] = {"mode": "fast"}
        config.save_project(cfg, h.paths)

    def test_fast_mode_keeps_the_plan_and_skips_qa_on_medium_tasks(self) -> None:
        self.fast_mode()
        self.start(Size.M)
        self.team.planner.append(PLAN)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        # A medium task always stops for the user's approval, in every mode.
        self.assertEqual(self.state(), State.PLAN_READY)
        self.assertTrue(flow.approve_plan(self.harness()).ok)
        self.team.implementer.append(edit((THEME, "val dark = true\n")))
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.state(), State.REVIEW_READY)
        self.assertEqual(self.roles(), ["planner", "implementer"])
        self.assertTrue(self.team.agent_calls[1].disable_mcp)
        self.assertEqual(self.team.agent_calls[1].effort, "medium")

    def test_a_risk_gets_qa_in_fast_mode(self) -> None:
        self.fast_mode()
        self.start(Size.S)
        risk = Finding("stack", Severity.WARNING, THEME, "a second image library", escalate=True)
        self.team.implementer.append(edit((THEME, "val dark = true\n")))
        self.team.qa.append(QA_PASS)
        with mock.patch.object(flow, "run_all", return_value=[risk]):
            result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        task = self.harness().store.require_active()
        self.assertEqual(task.size, Size.M)
        self.assertEqual(task.risks, ["stack: a second image library"])
        self.assertEqual(self.roles(), ["implementer", "qa"])
        self.assertEqual(task.state, State.REVIEW_READY)

    def test_a_risk_blocks_the_shortcut_past_qa(self) -> None:
        task = Task(id="t", title="t", request="r", type=TaskType.FEATURE, size=Size.M)
        task.efficiency_mode = "fast"
        task.state = State.CHECKING
        task.add_receipt("checks", "tree", "PASS")
        check_transition(task, State.REVIEW_READY, Limits(), tree="tree")
        task.risks.append("store: a new permission")
        with self.assertRaisesRegex(TaskError, "needs QA"):
            check_transition(task, State.REVIEW_READY, Limits(), tree="tree")

    def test_a_small_task_that_touches_many_files_grows_and_gets_qa(self) -> None:
        self.start(Size.S)
        many_files = tuple((f"f{i}.kt", f"val x{i} = {i}\n") for i in range(7))
        self.team.implementer.append(edit(*many_files))
        self.team.qa.append(QA_PASS)
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        task = self.harness().store.require_active()
        self.assertEqual(task.size, Size.M)
        self.assertEqual(self.roles(), ["implementer", "qa"])
        self.assertIn("touched 7 files", task.risks[0])

    def test_auto_mode_picks_preset_from_task_and_escalates_wide_edits(self) -> None:
        self.assertEqual(
            flow.choose_efficiency_mode("Fix badge", "Update label", TaskType.BUGFIX, Size.M)[0],
            "fast",
        )
        self.assertEqual(
            flow.choose_efficiency_mode(
                "Figma screen", "Match https://figma.com/file/123", TaskType.FEATURE, Size.M
            )[0],
            "balanced",
        )
        self.assertEqual(
            flow.choose_efficiency_mode(
                "DB migration", "Add Room migration for orders", TaskType.FEATURE, Size.M
            )[0],
            "thorough",
        )
        h = self.harness()
        cfg = config.load_project(h.paths)
        cfg["efficiency"] = {"mode": "auto"}
        config.save_project(cfg, h.paths)
        res = flow.start_task(
            self.harness(), "Fix button", "Update button spacing", TaskType.BUGFIX, Size.M
        )
        self.assertTrue(res.ok, res.message)
        self.assertIn("mode auto -> fast", res.message)
        self.team.planner.append(PLAN)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertTrue(flow.approve_plan(self.harness()).ok)
        # If the Implementer unexpectedly edits > 6 files, auto-escalate to balanced so QA runs.
        many_files = tuple((f"f{i}.kt", f"val x{i} = {i}\n") for i in range(7))
        self.team.implementer.append(edit(*many_files))
        self.team.qa.append(QA_PASS)
        out = flow.run_pipeline(self.harness())
        self.assertTrue(out.ok, out.message)
        self.assertEqual(self.roles(), ["planner", "implementer", "qa"])
        self.assertEqual(self.harness().store.require_active().efficiency_mode, "balanced")

    def test_planner_and_qa_receive_configured_user_language(self) -> None:
        h = self.harness()
        cfg = config.load_project(h.paths)
        lang = "Egyptian Arabic with English technical terms"
        cfg["lead"] = {"language": lang}
        config.save_project(cfg, h.paths)
        self.start(Size.M)
        self.team.planner.append(PLAN)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertIn(lang, self.team.prompts["planner"][0])
        self.assertTrue(flow.approve_plan(self.harness()).ok)
        self.team.implementer.append(edit((THEME, "val dark = true\n")))
        self.team.qa.append(QA_PASS)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertIn(lang, self.team.prompts["qa"][0])


class ScenarioTests(FlowTestCase):
    """A finished task leaves its story and its problems behind, readable after a push."""

    def finish(self) -> flow.Harness:
        h = self.harness()
        flow.tested(h, "user")
        self.assertTrue(flow.close(h).ok)
        return self.harness()

    def test_a_clean_small_task_is_done_first_time(self) -> None:
        self.start()
        self.team.implementer.append(edit(("README.md", "# My app\n")))
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        h = self.finish()
        text = (scenario.scenarios_dir(h.paths.dir) / "001-dark-mode.md").read_text()
        self.assertIn("Outcome: **done first time**", text)
        self.assertIn("## What you asked", text)
        self.assertIn("Add dark mode", text)
        self.assertIn("| implementer | agy |", text)
        items = scenario.load_problems(h.paths.dir)
        self.assertEqual([i["kind"] for i in items], ["task_end"])
        self.assertEqual(items[0]["outcome"], scenario.DONE_FIRST_TIME)
        self.assertIn(
            "1 finished task(s): 1 done first time", (h.paths.dir / "PROBLEMS.md").read_text()
        )

    def test_a_failed_review_and_a_change_request_are_problems(self) -> None:
        self.start(Size.M)
        self.team.planner.append(QUESTIONS)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertTrue(flow.answer(self.harness(), "Only settings").ok)
        self.team.planner.append(PLAN)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertTrue(flow.approve_plan(self.harness()).ok)
        self.team.implementer += [
            edit((THEME, "val dark = false\n")),
            edit((THEME, "val dark = true\n")),
            edit((THEME, "val dark = true // settings\n")),
        ]
        self.team.qa += [QA_FAIL, QA_PASS, QA_PASS]
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertTrue(flow.request_change(self.harness(), "Also label the switch").ok)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        h = self.finish()
        items = scenario.load_problems(h.paths.dir)
        kinds = [i["kind"] for i in items]
        self.assertEqual(kinds, ["review_failed", "change_requested", "task_end"])
        failed = items[0]
        self.assertEqual((failed["category"], failed["role"]), ("agent", "implementer"))
        self.assertEqual(failed["provider"], "agy")
        self.assertEqual(failed["detail"], f"[major] {THEME}: Nothing reads the flag")
        self.assertEqual(failed["reviewer"], "codex")
        self.assertEqual(items[1]["detail"], "Also label the switch")
        self.assertEqual(items[-1]["outcome"], scenario.DONE_WITH_REWORK)
        self.assertEqual(items[-1]["why"], "1 failed reviews, 1 change requests")
        text = (scenario.scenarios_dir(h.paths.dir) / "001-dark-mode.md").read_text()
        for part in (
            "## Questions and answers",
            "Which screens need dark mode?",
            "Only settings",
            "## Plan (version 1)",
            "AC1. The switch changes the theme",
            "## Review",
            "Round 1: FAIL",
            "Round 3: PASS",
            "## Problems",
            "## Timeline",
        ):
            self.assertIn(part, text)
        summary = scenario.summary(items)
        self.assertEqual(summary["by_agent"], {"implementer on agy": 1})

    def test_a_cancelled_task_records_why_it_stopped(self) -> None:
        self.start()
        h = self.harness()
        h.block(h.store.require_active(), "no provider could run")
        self.assertTrue(flow.cancel(self.harness()).ok)
        items = scenario.load_problems(self.harness().paths.dir)
        self.assertEqual(items[0]["kind"], "stopped")
        self.assertEqual(items[0]["category"], "provider")
        self.assertEqual(items[-1]["outcome"], scenario.STOPPED)

    def test_a_broken_scenario_never_blocks_the_task(self) -> None:
        self.start()
        self.team.implementer.append(edit(("README.md", "# My app\n")))
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        with mock.patch.object(scenario, "record", side_effect=OSError("disk full")):
            h = self.finish()
        self.assertEqual(h.store.finished()[0].state, State.CLOSED)

    def test_the_commands_list_and_show_scenarios(self) -> None:
        self.start()
        self.team.implementer.append(edit(("README.md", "# My app\n")))
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        out = io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch.object(Path, "cwd", return_value=self.root):
            self.assertEqual(cli.main(["scenarios", "001"]), 0)  # the active task, live
        self.assertIn("Outcome: **in progress", out.getvalue())
        self.finish()
        out = io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch.object(Path, "cwd", return_value=self.root):
            self.assertEqual(cli.main(["scenarios"]), 0)
            self.assertEqual(cli.main(["scenarios", "001"]), 0)
            self.assertEqual(cli.main(["problems"]), 0)
            self.assertEqual(cli.main(["scenarios", "999"]), 1)
        text = out.getvalue()
        self.assertIn("001-dark-mode", text)
        self.assertIn("done first time", text)
        self.assertIn("# Problems", text)
        self.assertIn("No scenario for 999", text)


class RouterTests(FlowTestCase):
    """Rework is the costliest token: after a failed fix or QA the Implementer steps up."""

    project_cfg = {
        "roles": {"implementer": {"providers": ["claude", "agy", "codex"]}},
        "allowed_models": {"claude": ["sonnet", "opus"]},
        "models": {"claude": {"implementer": {"S": "sonnet", "M": "sonnet"}}},
    }

    def efforts(self) -> list[str | None]:
        return [c.effort for c in self.team.agent_calls if c.role == "implementer"]

    def test_a_fix_that_fails_again_moves_to_a_stronger_allowed_model(self) -> None:
        self.start()
        self.team.implementer += [
            edit(("config.txt", f"key={FAKE_KEY}\n")),
            edit(("config.txt", f"key={FAKE_KEY}\n")),
            edit(("config.txt", "key=from-local-config\n")),
        ]
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        models = [m for _, role, m in self.team.models if role == "implementer"]
        self.assertEqual(models, ["sonnet", "sonnet", "opus"], "the first fix keeps the model")
        self.assertEqual(self.efforts(), ["low", "low", "low"])
        self.assertIn("steps up to claude opus because the checks failed again", result.message)
        task = self.harness().store.require_active()
        self.assertEqual(task.models["implementer"]["by"], "router")
        decision = [d for d in task.decisions if d["what"] == "model"][-1]
        self.assertEqual((decision["model"], decision["by"]), ("opus", "router"))
        pack = flow.review_report(self.harness()).message
        self.assertIn("implementer claude opus, low effort (the checks failed again", pack)

    def test_at_the_top_of_the_ladder_it_raises_effort(self) -> None:
        h = self.harness()
        cfg = config.load_project(h.paths)
        cfg["models"]["claude"]["implementer"]["S"] = "opus"
        config.save_project(cfg, h.paths)
        self.start()
        self.team.implementer += [
            edit(("config.txt", f"key={FAKE_KEY}\n")),
            edit(("config.txt", f"key={FAKE_KEY}\n")),
            edit(("config.txt", "key=from-local-config\n")),
        ]
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertEqual(self.efforts(), ["low", "low", "medium"])
        models = [m for _, role, m in self.team.models if role == "implementer"]
        self.assertEqual(models, ["opus", "opus", "opus"])

    def test_a_failed_qa_steps_up_once_per_round(self) -> None:
        self.start(Size.M)
        self.team.planner.append(PLAN)
        flow.run_pipeline(self.harness())
        self.assertTrue(flow.approve_plan(self.harness()).ok)
        self.team.implementer += [
            edit((THEME, "val dark = 1\n")),
            edit((THEME, "val dark = 2\n")),
        ]
        self.team.qa += [QA_FAIL, QA_PASS]
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        models = [m for _, role, m in self.team.models if role == "implementer"]
        self.assertEqual(models, ["sonnet", "opus"])
        self.assertEqual(self.efforts(), ["medium", "medium"])

    def test_the_users_choice_is_kept(self) -> None:
        self.start()
        chosen = flow.choose_model(
            self.harness(), "implementer", "claude:sonnet", "the user wants it", user_choice=True
        )
        self.assertTrue(chosen.ok)
        self.team.implementer += [
            edit(("config.txt", f"key={FAKE_KEY}\n")),
            edit(("config.txt", f"key={FAKE_KEY}\n")),
            edit(("config.txt", "key=from-local-config\n")),
        ]
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        models = [m for _, role, m in self.team.models if role == "implementer"]
        self.assertEqual(models, ["sonnet"] * 3)
        self.assertEqual(self.efforts(), ["low"] * 3)

    def test_it_can_be_turned_off(self) -> None:
        h = self.harness()
        cfg = config.load_project(h.paths)
        cfg["router"] = {"step_up": False}
        config.save_project(cfg, h.paths)
        self.start()
        self.team.implementer += [
            edit(("config.txt", f"key={FAKE_KEY}\n")),
            edit(("config.txt", f"key={FAKE_KEY}\n")),
            edit(("config.txt", "key=from-local-config\n")),
        ]
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        models = [m for _, role, m in self.team.models if role == "implementer"]
        self.assertEqual(models, ["sonnet"] * 3)

    def test_next_step(self) -> None:
        from mobile_harness.providers import models

        cfg = {"allowed_models": {"claude": ["haiku", "opus"], "codex": ["a", "c"]}}
        step = models.next_step(cfg, "claude", "haiku", "low")
        self.assertEqual((step.model, step.effort, step.what), ("opus", "low", "model"))
        step = models.next_step(cfg, "claude", "opus", "medium")
        self.assertEqual((step.model, step.effort, step.what), ("opus", "high", "effort"))
        self.assertIsNone(models.next_step(cfg, "claude", "opus", "high"))
        self.assertIsNone(models.next_step(cfg, "claude", "opus", None), "CLI default effort")
        # Codex has no ladder of ours: only effort, until the user gives one.
        self.assertEqual(models.next_step(cfg, "codex", "a", "low").what, "effort")
        cfg["router"] = {"ladder": {"codex": ["a", "b", "c"]}}
        self.assertEqual(models.next_step(cfg, "codex", "a", "low").model, "c")
        self.assertIn(
            "steps up: haiku → opus, then more effort", "\n".join(models.summary(cfg, "claude"))
        )
        bad = {"router": {"step_up": "yes", "ladder": {"x": [], "codex": "a"}}}
        self.assertEqual(
            models.problems(bad),
            [
                "router.step_up must be true or false",
                "router.ladder.x: unknown provider",
                "router.ladder.codex must be a list of model names, weakest first",
            ],
        )


class LessonTests(FlowTestCase):
    """A problem that comes back in two tasks becomes a suggested rule; you decide."""

    def secret_task(self) -> None:
        self.start()
        self.team.implementer += [
            edit(("config.txt", f"key={FAKE_KEY}\n")),
            edit(("config.txt", "key=from-local-config\n")),
        ]
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        h = self.harness()
        flow.tested(h, "user")
        closed = flow.close(h)
        self.assertTrue(closed.ok, closed.message)
        self.last_close = closed.message
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "--allow-empty", "-m", "task")

    def test_a_problem_in_two_tasks_is_suggested_then_saved_with_dates(self) -> None:
        self.secret_task()
        self.assertNotIn("keeps coming back", self.last_close, "one task is not a pattern")
        self.secret_task()
        self.assertIn("A problem keeps coming back (secrets, in 2 tasks)", self.last_close)
        self.assertIn("`mobile-harness lessons add secrets`", self.last_close)
        report = flow.lessons_report(self.harness())
        self.assertIn("- secrets: Never write keys", report)
        self.assertIn("seen in 2 tasks: 001-dark-mode, 002-dark-mode", report)

        self.assertFalse(flow.add_lesson(self.harness(), "rtl").ok)
        saved = flow.add_lesson(self.harness(), "secrets")
        self.assertTrue(saved.ok, saved.message)
        rules = self.harness().paths.rules.read_text(encoding="utf-8")
        self.assertRegex(
            rules,
            r"- Never write keys.*_\(lesson secrets: seen in 2 tasks; added \d{4}-\d\d-\d\d; "
            r"review \d{4}-\d\d-\d\d\)_",
        )
        self.assertIn("Never write keys", self.harness().project_rules("implementer"))
        report = flow.lessons_report(self.harness())
        self.assertNotIn("Suggested rules", report, "a saved lesson is not suggested again")
        self.assertIn("- secrets: added", report)
        self.assertIn("0 tasks since, has not come back", report)

    def test_keep_moves_the_review_date(self) -> None:
        from datetime import date

        from mobile_harness.core import lessons

        h = self.harness()
        h.paths.rules.write_text(
            "# Project rules\n\n- Use start and end. _(lesson rtl: seen in 2 tasks; "
            "added 2026-01-01; review 2026-04-01)_\n",
            encoding="utf-8",
        )
        report = lessons.report([], h.paths.rules.read_text(), date(2026, 5, 1))
        self.assertIn("REVIEW DUE", report)
        self.assertIn("lessons keep <key>", report)
        self.assertFalse(flow.keep_lesson(h, "secrets").ok)
        self.assertTrue(flow.keep_lesson(h, "rtl").ok)
        kept = lessons.saved(h.paths.rules.read_text())[0]
        self.assertGreater(kept.review, "2026-04-01")
        self.assertEqual(kept.added, "2026-01-01")


class LessonUnitTests(TempHomeTestCase):
    def items(self) -> list[dict[str, Any]]:
        def end(task: str, at: str) -> dict[str, Any]:
            return {"task": task, "at": at, "kind": "task_end"}

        return [
            {"task": "001", "kind": "checks_failed", "detail": "[i18n] a.kt:3: text [compile] x"},
            end("001", "2026-01-01T10:00:00"),
            {"task": "002", "kind": "checks_failed", "detail": "[i18n] b.kt:9: text"},
            {"task": "002", "kind": "plan_gaps", "detail": "AC2 is not covered"},
            {"task": "002", "kind": "agent_run_failed", "provider": "codex"},
            {"task": "002", "kind": "agent_run_failed", "provider": "codex"},
            end("002", "2026-01-02T10:00:00"),
            {"task": "003", "kind": "plan_gaps", "detail": "AC1 is not covered"},
            {"task": "003", "kind": "agent_run_failed", "provider": "codex"},
            {"task": "003", "kind": "build_environment", "detail": "no JDK"},
            end("003", "2026-01-03T10:00:00"),
            {"task": "004", "kind": "checks_failed", "detail": "[i18n] open task: not counted"},
        ]

    def test_suggestions_rules_first_then_advice(self) -> None:
        from mobile_harness.core import lessons

        found = lessons.suggest(self.items())
        self.assertEqual([s.key for s in found], ["i18n", "plans", "cli-codex"])
        self.assertEqual(found[0].tasks, ["001", "002"], "the open task is left out")
        self.assertTrue(found[1].rule.startswith("Give every acceptance criterion"))
        self.assertEqual(found[2].rule, "")
        self.assertIn("codex failed 3 times in 2 tasks", found[2].advice)
        # compile was seen once; build_environment once: not a pattern
        self.assertEqual(lessons.suggest(self.items(), recent=1), [])

    def test_a_rule_already_written_by_hand_is_not_suggested(self) -> None:
        from mobile_harness.core import lessons

        text = "- " + lessons.GATE_RULES["i18n"] + "\n"
        self.assertNotIn("i18n", [s.key for s in lessons.suggest(self.items(), text)])

    def test_effect_counts_tasks_since_and_where_it_came_back(self) -> None:
        from mobile_harness.core import lessons

        text = "- x _(lesson i18n: seen in 2 tasks; added 2026-01-01; review 2026-04-01)_\n"
        [saved] = lessons.with_effect(lessons.saved(text), self.items())
        self.assertEqual((saved.since, saved.back_in), (2, ["002"]))


class LeadSpendTests(FlowTestCase):
    """The Lead's own Claude Code session is counted from its transcripts."""

    @staticmethod
    def reply(at: str, msg: str, tokens: int, session: str = "lead-1") -> str:
        return json.dumps(
            {
                "type": "assistant",
                "timestamp": at,
                "sessionId": session,
                "requestId": f"req-{msg}",
                "message": {
                    "id": msg,
                    "usage": {
                        "input_tokens": tokens,
                        "output_tokens": 10,
                        "cache_read_input_tokens": 5000,
                        "cache_creation_input_tokens": 100,
                    },
                },
            }
        )

    def test_usage_counts_each_reply_once_inside_the_window(self) -> None:
        from mobile_harness.core import lead_usage

        folder = self.tmp / "claude" / "projects" / lead_usage.project_folder_name(self.root)
        folder.mkdir(parents=True)
        (folder / "lead-1.jsonl").write_text(
            "\n".join(
                [
                    self.reply("2026-01-01T09:00:00Z", "early", 999),  # before the task
                    self.reply("2026-01-01T10:00:00.500Z", "a", 1000),
                    self.reply("2026-01-01T10:00:00.500Z", "a", 1000),  # same reply, 2nd block
                    self.reply("2026-01-01T10:05:00Z", "b", 2000),
                    json.dumps({"type": "user", "timestamp": "2026-01-01T10:01:00Z"}),
                    "not json {",
                    self.reply("2026-01-01T12:00:00Z", "late", 999),  # after the task
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        (folder / "team-1.jsonl").write_text(
            self.reply("2026-01-01T10:02:00Z", "t", 50000, session="team-1") + "\n",
            encoding="utf-8",
        )
        files = lead_usage.transcripts(self.root, [self.tmp / "claude"])
        self.assertEqual(len(files), 2)
        usage = lead_usage.usage_between(
            files, "2026-01-01T09:30:00+00:00", "2026-01-01T11:00:00+00:00", {"team-1"}
        )
        self.assertEqual((usage.input_tokens, usage.output_tokens), (3000, 20))
        self.assertEqual((usage.cache_read_tokens, usage.cache_write_tokens), (10000, 200))
        self.assertEqual(usage.billable_tokens, 3220)
        self.assertEqual(
            lead_usage.project_folder_name(Path("/Users/me/my.app")), "-Users-me-my-app"
        )

    def test_a_closed_task_records_the_leads_spend(self) -> None:
        from datetime import UTC, datetime

        from mobile_harness.core import lead_usage, metrics

        home = self.tmp / "claude"
        # The project as the harness found it (on macOS /var is really /private/var).
        folder = home / "projects" / lead_usage.project_folder_name(self.harness().root)
        folder.mkdir(parents=True)
        self.start()
        self.team.implementer.append(edit(("README.md", "# My app\n")))
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        now = datetime.now(UTC).isoformat()
        (folder / "lead-1.jsonl").write_text(self.reply(now, "m1", 4000) + "\n", "utf-8")
        # The team's own session (its id is in the ledger) is not the Lead's.
        (folder / "agy-session.jsonl").write_text(
            self.reply(now, "m2", 9000, session="agy-session") + "\n", "utf-8"
        )
        with mock.patch.object(lead_usage, "config_dirs", return_value=[home]):
            h = self.harness()
            flow.tested(h, "user")
            self.assertTrue(flow.close(h).ok)
        h = self.harness()
        [row] = metrics.load(h.paths.metrics)
        self.assertEqual(row["lead_tokens"], 4110)
        self.assertIn("The Lead's own Claude Code session spent 4.1k more", metrics.text([row]))
        text = (scenario.scenarios_dir(h.paths.dir) / "001-dark-mode.md").read_text()
        self.assertIn("the Lead's Claude Code session: 4,110 tokens", text)

    def test_another_lead_is_not_counted(self) -> None:
        h = self.harness()
        h.cfg.setdefault("lead", {})["provider"] = "codex"
        self.start()
        self.assertIsNone(h.lead_spend(h.store.require_active()))
