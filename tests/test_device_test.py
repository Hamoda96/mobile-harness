"""Agent device tests: the device session, the guard, the evidence check and the flow."""

from __future__ import annotations

import io
import json
import os
import time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

from mobile_harness import cli
from mobile_harness.config.schema import DEFAULT_GLOBAL, DEFAULT_PROJECT, deep_merge, validate
from mobile_harness.core import device_session, evidence, flow
from mobile_harness.core.locks import LockBusy
from mobile_harness.core.tasks import Limits, Size, State, TaskError, TaskType, check_transition
from mobile_harness.doctor import device_test_checks
from mobile_harness.guard.hook import run_hook
from mobile_harness.guard.policy import Policy, Verdict
from mobile_harness.mcp.catalog import find
from mobile_harness.platforms.results import Crash, DeviceTarget, Installed
from mobile_harness.providers.base import AgentResult
from mobile_harness.providers.claude import ClaudeProvider
from mobile_harness.providers.errors import ErrorKind
from mobile_harness.providers.fallback import Health, candidates
from mobile_harness.providers.runner import model_for
from mobile_harness.providers.schemas import TESTER, validate_json

from .helpers import TempHomeTestCase, git, make_repo
from .test_flow import PLAN, QA_PASS, FlowTestCase, edit

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 64
MP4 = b"\0\0\0\x18ftypmp42" + b"\0" * 64
AD = "mcp__agent-device__"
AGENT_DEVICE = {"mcpServers": {"agent-device": {"command": "npx", "args": ["agent-device"]}}}
TASK = "007-dark-mode"


def answer(files: list[str], status: str = "passed", **check: Any) -> dict[str, Any]:
    return {
        "status": status,
        "summary": "Tried it on the emulator.",
        "device": "Pixel 8 emulator",
        "checks": [
            {
                "ac": None,
                "what": "The settings screen shows the switch",
                "result": "passed",
                "evidence": files,
                "note": "The switch is on the screen",
                **check,
            }
        ],
        "issues": [],
        "restored": True,
        "could_not": [],
        "flows": [],
    }


class SessionTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")
        self.folder = self.root / ".mobile-harness" / "runs" / TASK / "tester-1" / "evidence"

    def start(self, minutes: float = 5) -> device_session.DeviceSession:
        return device_session.start(
            self.root,
            TASK,
            minutes=minutes,
            device="Pixel 8 (emulator-5554)",
            platform="android",
            why="asked",
            evidence=self.folder,
        )

    def test_a_session_covers_only_its_tester(self) -> None:
        self.assertIsNone(device_session.current(self.root))
        session = self.start()
        self.assertEqual(session.minutes_left(now=session.until - 300), 5)
        self.assertEqual(session.minutes_left(now=session.until - 241), 5)
        self.assertEqual(session.minutes_left(now=session.until - 30), 1)
        self.assertEqual(session.minutes_left(now=session.until), 0)
        self.assertEqual(session.minutes_left(now=session.until + 60), 0)
        self.assertEqual(device_session.for_agent(self.root, "tester", TASK), session)
        self.assertIsNone(device_session.for_agent(self.root, "tester", "008-other"))
        self.assertIsNone(device_session.for_agent(self.root, "qa", TASK))
        self.assertIsNone(device_session.for_agent(self.root, "lead", TASK))
        self.assertIsNone(device_session.for_agent(self.root, "tester", None))
        self.assertIsNone(device_session.current(self.root, now=time.time() + 600), "expired")
        device_session.end(self.root)
        self.assertIsNone(device_session.current(self.root))

    def test_a_changed_or_broken_file_grants_nothing(self) -> None:
        self.start()
        path = device_session.path(self.root)
        data = json.loads(path.read_text(encoding="utf-8"))
        for change in ({"role": "implementer"}, {"evidence": "runs/evidence"}, {"until": "x"}):
            path.write_text(json.dumps({**data, **change}), encoding="utf-8")
            self.assertIsNone(device_session.current(self.root), change)
        path.write_text("{", encoding="utf-8")
        self.assertIsNone(device_session.current(self.root))

    def test_inside(self) -> None:
        folder = str(self.folder)
        self.assertTrue(device_session.inside(str(self.folder / "home.png"), folder))
        self.assertTrue(device_session.inside(str(self.folder / "a" / "b.mp4"), folder))
        self.assertFalse(device_session.inside(folder, folder))
        self.assertFalse(device_session.inside(str(self.folder / ".." / "x.png"), folder))
        self.assertFalse(device_session.inside("home.png", folder), "relative paths never are")
        self.assertFalse(device_session.inside(str(self.root / "x.png"), folder))


class GuardTests(SessionTests):
    def policy(self, role: str = "tester", task: str | None = TASK) -> Policy:
        return Policy(self.root, {}, role, task)

    def mcp(self, tool: str, role: str = "tester", task: str | None = TASK, **args: Any) -> Any:
        return self.policy(role, task).check_mcp(AD + tool, args)

    def test_the_tester_taps_only_while_its_test_runs(self) -> None:
        self.assertEqual(self.mcp("devices").verdict, Verdict.ALLOW, "reading needs no test")
        denied = self.mcp("press", ref="@e3")
        self.assertEqual(denied.verdict, Verdict.DENY)
        self.assertIn("the device test is over, or it never started", denied.reason)
        self.start()
        for tool in ("open", "press", "snapshot", "fill", "scroll", "back", "close"):
            self.assertEqual(self.mcp(tool).verdict, Verdict.ALLOW, tool)
        self.assertEqual(self.mcp("press", task="008-other").verdict, Verdict.DENY)
        self.assertEqual(self.mcp("press", role="qa").verdict, Verdict.DENY)
        self.assertEqual(self.mcp("press", role="lead").verdict, Verdict.ASK)
        self.assertEqual(self.mcp("press", role="implementer").verdict, Verdict.ASK)
        device_session.end(self.root)
        self.assertEqual(self.mcp("press").verdict, Verdict.DENY)

    def test_files_go_to_the_evidence_folder(self) -> None:
        self.start()
        inside = str(self.folder / "settings.png")
        self.assertEqual(self.mcp("screenshot", path=inside).verdict, Verdict.ALLOW)
        self.assertEqual(
            self.mcp("record", action="start", path=str(self.folder / "flow.mp4")).verdict,
            Verdict.ALLOW,
        )
        for value in (str(self.root / "app.png"), "settings.png", str(Path.home() / ".zshrc")):
            refused = self.mcp("screenshot", path=value)
            self.assertEqual(refused.verdict, Verdict.DENY, value)
            self.assertIn("outside the device test's evidence folder", refused.reason)
        self.assertEqual(
            self.mcp("close", saveScript=str(self.root / "s.ad")).verdict, Verdict.DENY
        )
        self.assertEqual(self.mcp("close", saveScript=True).verdict, Verdict.ALLOW)
        lead = self.mcp("screenshot", role="lead", path=str(self.root / "app.png"))
        self.assertEqual(lead.verdict, Verdict.ASK, "outside a test, the user decides")

    def test_destructive_calls_are_refused_in_a_test(self) -> None:
        self.start()
        self.assertEqual(
            self.mcp("settings", setting="appearance", state="dark").verdict, Verdict.ALLOW
        )
        for tool, args in (
            ("settings", {"setting": "clear-app-state"}),
            ("settings", {"setting": "reset-keychain"}),
            ("uninstall", {"app": "com.x"}),
            ("install", {"appPath": "/tmp/other.apk"}),
            ("reinstall", {"appPath": "/tmp/x.apk"}),
            ("replay", {"path": str(self.folder / "x.ad")}),
            ("artifacts", {}),
        ):
            self.assertEqual(self.mcp(tool, **args).verdict, Verdict.DENY, tool)
            self.assertEqual(self.mcp(tool, role="lead", **args).verdict, Verdict.ASK, tool)

    def test_batches_are_checked_step_by_step(self) -> None:
        self.start()
        shot = {"command": "screenshot", "input": {"path": str(self.folder / "a.png")}}
        press = {"command": "press", "input": {"ref": "@e1"}}
        self.assertEqual(self.mcp("batch", steps=[press, shot]).verdict, Verdict.ALLOW)
        self.assertEqual(self.mcp("batch", steps=json.dumps([press])).verdict, Verdict.ALLOW)
        for steps in (
            [press, {"command": "uninstall", "input": {}}],
            [{"command": "settings", "input": {"setting": "clear-app-state"}}],
            [{"command": "screenshot", "input": {"path": str(self.root / "a.png")}}],
            [{"command": "rm-rf", "input": {}}],
            [{"command": "batch", "input": {"steps": []}}],
            "not json",
            {"command": "press"},
        ):
            refused = self.mcp("batch", steps=steps)
            self.assertEqual(refused.verdict, Verdict.DENY, steps)

    def test_the_command_line_always_asks_for_the_device(self) -> None:
        self.start()
        lead = self.policy("lead")
        for command, expected in (
            ("agent-device devices", Verdict.ALLOW),
            ("agent-device doctor", Verdict.ALLOW),
            ("agent-device device status", Verdict.ALLOW),
            ("agent-device device release --stale", Verdict.ASK),
            ("agent-device press @e3", Verdict.ASK),
            ("agent-device uninstall com.x", Verdict.ASK),
            ("agent-device takeover", Verdict.ASK),
            ("agent-device mcp", Verdict.DENY),
        ):
            self.assertEqual(lead.check_command(command).verdict, expected, command)
        tester = self.policy()
        self.assertNotEqual(tester.check_command("agent-device press @e3").verdict, Verdict.ALLOW)

    def test_asking_for_a_device_test_needs_the_user(self) -> None:
        lead = self.policy("lead", None)
        for command, expected in (
            ("mobile-harness task device-test --note -", Verdict.ASK),
            ("mobile-harness task device-test --stop", Verdict.ALLOW),
            ("mobile-harness task show device", Verdict.ALLOW),
        ):
            self.assertEqual(lead.check_command(command).verdict, expected, command)
        tester = self.policy().check_command("mobile-harness task device-test")
        self.assertEqual(tester.verdict, Verdict.DENY)

    def test_the_hook_lets_the_tester_through_in_every_cli(self) -> None:
        self.start()
        env = {**os.environ, "MOBILE_HARNESS_ROLE": "tester", "MOBILE_HARNESS_TASK": TASK}
        claude = {"cwd": str(self.root), "tool_name": AD + "press", "tool_input": {"ref": "@e2"}}
        self.assertEqual(run_hook("claude", json.dumps(claude), env), (0, "", ""))
        self.assertEqual(run_hook("codex", json.dumps(claude), env)[0], 0)
        agy = {
            "cwd": str(self.root),
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {
                    "ServerName": "agent-device",
                    "ToolName": "screenshot",
                    "Arguments": json.dumps({"path": str(self.root / "x.png")}),
                },
            },
        }
        self.assertEqual(json.loads(run_hook("agy", json.dumps(agy), env)[1])["decision"], "deny")
        other = {**env, "MOBILE_HARNESS_TASK": "008-other"}
        self.assertEqual(run_hook("codex", json.dumps(claude), other)[0], 2)


class EvidenceTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")
        self.folder = self.root / ".mobile-harness" / "runs" / TASK / "tester-1" / "evidence"
        self.folder.mkdir(parents=True)
        self.keep = self.root / ".mobile-harness" / "tasks" / "active" / TASK / "evidence"
        self.started = time.time()

    def write(self, name: str, data: bytes, folder: Path | None = None) -> str:
        path = (folder or self.folder) / name
        path.write_bytes(data)
        return str(path)

    def test_kinds(self) -> None:
        self.assertEqual(evidence.kind_of(Path(self.write("a.png", PNG))), "screenshot")
        self.assertEqual(evidence.kind_of(Path(self.write("a.jpg", JPEG))), "screenshot")
        self.assertEqual(evidence.kind_of(Path(self.write("a.mp4", MP4))), "video")
        self.assertIsNone(evidence.kind_of(Path(self.write("a.txt", b"hello, I am a png"))))
        self.assertIsNone(evidence.kind_of(self.folder / "missing.png"))

    def test_only_real_new_files_in_the_folder_are_kept(self) -> None:
        good = self.write("settings.png", PNG)
        clip = self.write("flow.mp4", MP4)
        fake = self.write("fake.png", b"not an image")
        old = self.write("old.png", PNG)
        os.utime(old, (self.started - 600, self.started - 600))
        outside = self.write("outside.png", PNG, self.root)
        self.write("relative.jpg", JPEG)
        named = [good, clip, fake, old, outside, "relative.jpg", good, str(self.folder / "no.png")]
        link = self.folder / "link.png"
        try:
            link.symlink_to(outside)
            named.append(str(link))
        except (OSError, NotImplementedError):
            link = None
        kept, rejected = evidence.collect(
            named, self.folder, self.keep, self.root, "device-1", self.started
        )
        prefix = ".mobile-harness/tasks/active/007-dark-mode/evidence/device-1"
        self.assertEqual(
            kept,
            {
                good: f"{prefix}-01-settings.png",
                clip: f"{prefix}-02-flow.mp4",
                "relative.jpg": f"{prefix}-03-relative.jpg",
            },
        )
        self.assertTrue((self.root / kept[good]).exists())
        self.assertFalse(Path(good).exists(), "moved, not copied")
        reasons = "\n".join(rejected)
        self.assertIn(f"{fake}: not a PNG, JPEG, MP4 or MOV file", reasons)
        self.assertIn(f"{old}: older than this device test", reasons)
        self.assertIn(f"{outside}: not in the evidence folder", reasons)
        self.assertIn("no.png: not found", reasons)
        if link is not None:
            self.assertIn(f"{link}: a link, not a file", reasons)

    def test_judge(self) -> None:
        kept = {"/e/a.png": "kept/a.png"}
        passed = answer(["/e/a.png"])
        self.assertEqual(evidence.judge(passed, [], kept, []), ("PASS", []))
        status, reasons = evidence.judge(answer(["/e/b.png"]), [], kept, [])
        self.assertEqual(status, "PARTIAL")
        self.assertIn("No screenshot or video shows: The settings screen shows the switch", reasons)
        status, reasons = evidence.judge(passed, [1, 2], kept, [])
        self.assertEqual(
            (status, reasons),
            ("PARTIAL", ["AC1 was not shown on the device.", "AC2 was not shown on the device."]),
        )
        self.assertEqual(evidence.judge(answer(["/e/a.png"], ac=1), [1], kept, [])[0], "PASS")
        failed = answer(["/e/a.png"], result="failed")
        self.assertEqual(
            evidence.judge(failed, [], kept, []),
            ("FAIL", ["Failed: The settings screen shows the switch"]),
        )
        issue = {
            **passed,
            "issues": [
                {"severity": "major", "problem": "Text is cut", "steps": "x", "evidence": []}
            ],
        }
        self.assertEqual(
            evidence.judge(issue, [], kept, []), ("FAIL", ["Major issue: Text is cut"])
        )
        minor = {**passed, "issues": [{**issue["issues"][0], "severity": "minor"}]}
        self.assertEqual(evidence.judge(minor, [], kept, [])[0], "PASS")
        crashed = evidence.judge(passed, [], kept, ["NullPointerException at Main.kt:3"])
        self.assertEqual(crashed[0], "FAIL")
        unchecked = answer(["/e/a.png"], result="could_not_check")
        self.assertEqual(
            evidence.judge(unchecked, [], kept, [])[1],
            ["Could not check: The settings screen shows the switch"],
        )
        nothing = {**passed, "checks": []}
        self.assertEqual(
            evidence.judge(nothing, [], kept, []), ("PARTIAL", ["It checked nothing."])
        )
        could_not = {**passed, "status": "could_not_run", "could_not": ["No emulator"]}
        self.assertEqual(evidence.judge(could_not, [], kept, []), ("NOT_RUN", ["No emulator"]))

    def test_criteria_and_languages(self) -> None:
        plan = {
            "acceptance": [
                {"id": 1, "text": "a", "evidence": "test"},
                {"id": 2, "text": "b", "evidence": "screenshot"},
                {"id": 3, "text": "c", "evidence": "manual"},
            ]
        }
        self.assertEqual(evidence.device_criteria(plan), [2, 3])
        self.assertEqual(evidence.device_criteria(None), [])
        self.assertEqual(evidence.rtl_locale({"locales": {"supported": ["en", "ar-EG"]}}), "ar-EG")
        self.assertEqual(evidence.rtl_locale({"locales": {"supported": ["en", "de"]}}), "")

    def test_the_schema_takes_a_real_answer(self) -> None:
        self.assertEqual(validate_json(answer(["/e/a.png"]), TESTER), [])
        broken = {**answer([]), "restored": "yes"}
        self.assertTrue(validate_json(broken, TESTER))


class DeviceFlowCase(FlowTestCase):
    """A project with agent-device for Claude, and a fake emulator."""

    def setUp(self) -> None:
        super().setUp()
        (self.root / ".mcp.json").write_text(json.dumps(AGENT_DEVICE), encoding="utf-8")
        self.commit()
        self.lock = self.tmp / "locks" / "device-emulator-5554.lock"
        target = DeviceTarget("android", "emulator-5554", "Pixel 8", self.lock)
        self.installs: list[str] = []
        self.install_result = Installed(True, "Installed.", "com.x.app")
        self.crashes: list[Crash] = []
        self.job = flow.DeviceJob(
            target,
            lambda: self.installs.append("install") or self.install_result,
            lambda: 1000.0,
            lambda since, app: self.crashes,
        )
        self.why = ""
        for _name, value in (
            (
                "device_test_platforms",
                mock.patch.object(flow, "device_test_platforms", return_value=["android"]),
            ),
            (
                "device_job",
                mock.patch.object(
                    flow,
                    "device_job",
                    side_effect=lambda h, platform: (None if self.why else self.job, self.why),
                ),
            ),
        ):
            value.start()
            self.addCleanup(value.stop)

    def commit(self) -> None:
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "agent-device")

    def finished(self) -> None:
        """A small change, checked and ready for review."""
        self.start()
        self.team.implementer.append(edit(("README.md", "# My app\n")))
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertEqual(self.state(), State.REVIEW_READY)

    def scripted_tester(self, *names: str, **kw: Any) -> Any:
        def run(root: Path) -> dict[str, Any]:
            session = device_session.current(root)
            assert session is not None, "the device session covers the tester's run"
            self.session = session
            files = []
            for name in names:
                path = Path(session.evidence) / name
                path.write_bytes(MP4 if name.endswith(".mp4") else PNG)
                files.append(str(path))
            return answer(files, **kw)

        return run


class DeviceFlowTests(DeviceFlowCase):
    def test_an_asked_device_test_passes_with_real_screenshots(self) -> None:
        self.finished()
        h = self.harness()
        asked = flow.request_device_test(h, "Open settings and flip dark mode")
        self.assertTrue(asked.ok, asked.message)
        self.assertEqual(self.state(), State.DEVICE_TEST)
        self.team.tester.append(self.scripted_tester("settings.png"))
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        self.assertIn("Device test (claude, Pixel 8 (emulator-5554)): PASS", result.message)
        h = self.harness()
        task = h.store.require_active()
        self.assertEqual(task.state, State.REVIEW_READY)
        self.assertEqual(task.verified_by, "agent")
        receipt = task.latest_receipt("device")
        assert receipt is not None
        self.assertEqual((receipt["status"], receipt["why"]), ("PASS", "asked"))
        self.assertIsNone(device_session.current(self.root), "the session ends with the test")
        self.assertEqual(self.installs, ["install"])
        kept = f".mobile-harness/tasks/active/{task.id}/evidence/device-1-01-settings.png"
        self.assertTrue((self.root / kept).exists())
        saved = h.load_json(task, "device-test.json")
        self.assertEqual(saved["files"], [kept])
        self.assertEqual(saved["note"], "Open settings and flip dark mode")

        [call] = [c for c in self.team.agent_calls if c.role == "tester"]
        self.assertFalse(call.write)
        self.assertEqual(call.env["MOBILE_HARNESS_ROLE"], "tester")
        self.assertEqual(call.env["MOBILE_HARNESS_TASK"], task.id)
        self.assertEqual(call.env["FLUTTER_SUPPRESS_ANALYTICS"], "true", "telemetry off")
        self.assertIn(AD + "press", call.allowed_tools)
        self.assertNotIn(AD + "uninstall", call.allowed_tools)
        self.assertNotIn(AD + "install", call.allowed_tools)
        self.assertIsNone(call.resume)
        for text in (
            'serial "emulator-5554"',
            "com.x.app",
            str(Path(self.session.evidence)),
            "Open settings and flip dark mode",
            "README.md",
        ):
            self.assertIn(text, call.prompt)
        argv, _ = ClaudeProvider().command(call, "claude")
        self.assertIn("--disallowedTools=Edit,Write,MultiEdit,NotebookEdit", argv)
        self.assertEqual(
            [p for p, role in self.team.calls if role == "tester"],
            ["claude"],
            "only a CLI with agent-device can test: codex comes first for QA, but has none",
        )

        pack = flow.review_report(h).message
        self.assertIn(f"✓ The settings screen shows the switch: {kept}", pack)
        self.assertIn("Tested on a device by: agent.", pack)
        self.assertTrue(flow.tested(h, "agent").ok)
        self.assertTrue(flow.close(h).ok)

    def test_the_other_vendor_tests_when_it_can(self) -> None:
        codex = '[mcp_servers.agent-device]\ncommand = "npx"\nargs = ["agent-device"]\n'
        (self.root / ".codex").mkdir()
        (self.root / ".codex" / "config.toml").write_text(codex, encoding="utf-8")
        self.commit()
        self.finished()
        flow.request_device_test(self.harness())
        self.team.tester.append(self.scripted_tester("home.png"))
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertEqual([p for p, role in self.team.calls if role == "tester"], ["codex"])
        [call] = [c for c in self.team.agent_calls if c.role == "tester"]
        self.assertEqual(call.allowed_tools, (), "Codex gets no Claude allowlist")

    def test_a_claim_without_real_files_does_not_count(self) -> None:
        self.finished()
        flow.request_device_test(self.harness())

        def fake(root: Path) -> dict[str, Any]:
            session = device_session.current(root)
            assert session is not None
            (Path(session.evidence) / "shot.png").write_text("not an image", encoding="utf-8")
            return answer([str(Path(session.evidence) / "shot.png"), "/tmp/elsewhere.png"])

        self.team.tester.append(fake)
        flow.run_pipeline(self.harness())
        h = self.harness()
        task = h.store.require_active()
        self.assertEqual(task.latest_receipt("device")["status"], "PARTIAL")  # type: ignore[index]
        self.assertIsNone(task.verified_by)
        pack = flow.review_report(h).message
        self.assertIn("PARTIAL (not everything was shown)", pack)
        self.assertIn("No screenshot or video shows: The settings screen shows the switch", pack)
        self.assertIn("not a PNG, JPEG, MP4 or MOV file", pack)
        self.assertIn("Tested on a device: not yet.", pack)
        self.assertFalse(flow.tested(h, "agent").ok)
        self.assertFalse(flow.tested(h, "both").ok)

    def test_a_crash_during_the_test_fails_it(self) -> None:
        self.finished()
        self.crashes = [Crash("com.x.app", "java.lang.NullPointerException", "Main.kt:3")]
        flow.request_device_test(self.harness())
        self.team.tester.append(self.scripted_tester("home.png"))
        result = flow.run_pipeline(self.harness())
        self.assertIn(
            "The app crashed during the test: java.lang.NullPointerException at Main.kt:3",
            result.message,
        )
        task = self.harness().store.require_active()
        self.assertEqual(task.latest_receipt("device")["status"], "FAIL")  # type: ignore[index]
        self.assertIsNone(task.verified_by)

    def test_when_it_cannot_run_the_task_goes_back_to_review(self) -> None:
        self.finished()
        cases: list[tuple[str, Any]] = [
            (
                "no device or emulator is connected",
                lambda: setattr(self, "why", "no device or emulator is connected"),
            ),
            (
                "the app was not installed: :app:installDebug failed",
                lambda: setattr(
                    self, "install_result", Installed(False, ":app:installDebug failed")
                ),
            ),
            (
                "No provider could run this step",
                lambda: self.team.tester.append(
                    AgentResult("x", ok=False, error=ErrorKind.TIMEOUT, error_message="too slow")
                ),
            ),
            ("unexpected error (boom)", lambda: self.team.tester.append(self.boom)),
        ]
        for expected, arrange in cases:
            self.why = ""
            self.install_result = Installed(True, "Installed.", "com.x.app")
            arrange()
            flow.request_device_test(self.harness())
            result = flow.run_pipeline(self.harness())
            self.assertIn(expected, result.message)
            task = self.harness().store.require_active()
            self.assertEqual(task.state, State.REVIEW_READY, expected)
            self.assertEqual(task.latest_receipt("device")["status"], "NOT_RUN")  # type: ignore[index]
            self.assertIsNone(device_session.current(self.root))
        with mock.patch.object(
            flow, "file_lock", side_effect=LockBusy(self.lock, {"purpose": "smoke launch"})
        ):
            flow.request_device_test(self.harness())
            busy = flow.run_pipeline(self.harness())
        self.assertIn("Pixel 8 is busy (smoke launch)", busy.message)
        (self.root / ".mcp.json").unlink()
        calls = len(self.team.calls)
        flow.request_device_test(self.harness())
        missing = flow.run_pipeline(self.harness())
        self.assertIn("agent-device is not set up for the agents", missing.message)
        self.assertEqual(len(self.team.calls), calls, "no agent ran")

    def boom(self, root: Path) -> dict[str, Any]:
        raise RuntimeError("boom")

    def test_only_a_finished_change_and_never_a_review(self) -> None:
        self.start()
        refused = flow.request_device_test(self.harness())
        self.assertFalse(refused.ok)
        self.assertIn("ready for review", refused.message)
        flow.cancel(self.harness())
        task = self.harness().store.finished()[-1]
        task.type, task.state = TaskType.REVIEW, State.REVIEW_READY
        with self.assertRaises(TaskError) as raised:
            check_transition(task, State.DEVICE_TEST, Limits())
        self.assertIn("A review task has no app change to try on a device.", str(raised.exception))

    def test_stop_and_cancel_end_the_session(self) -> None:
        self.finished()
        flow.request_device_test(self.harness(), platform="android")
        device_session.start(
            self.root,
            self.harness().store.require_active().id,
            minutes=5,
            device="d",
            platform="android",
            why="asked",
            evidence=self.tmp / "e",
        )
        stopped = flow.stop_device_test(self.harness())
        self.assertTrue(stopped.ok, stopped.message)
        self.assertIsNone(device_session.current(self.root))
        self.assertEqual(self.state(), State.REVIEW_READY)
        self.assertIn("Device test (", flow.review_report(self.harness()).message)
        self.assertIn("stopped by you", flow.review_report(self.harness()).message)
        self.assertFalse(flow.stop_device_test(self.harness()).ok)
        flow.request_device_test(self.harness())
        device_session.start(
            self.root,
            self.harness().store.require_active().id,
            minutes=5,
            device="d",
            platform="android",
            why="asked",
            evidence=self.tmp / "e",
        )
        flow.cancel(self.harness())
        self.assertIsNone(device_session.current(self.root))

    def test_a_change_request_needs_a_new_device_test(self) -> None:
        self.finished()
        h = self.harness()
        flow.tested(h, "user")
        flow.request_change(h, "Make the switch bigger")
        self.assertIsNone(self.harness().store.require_active().verified_by)


class AgentTesterSettingTests(DeviceFlowCase):
    project_cfg: dict[str, Any] = {"device": {"tester": "agent"}}

    def test_every_new_version_is_tried_once(self) -> None:
        self.start(Size.M)
        self.team.planner.append(PLAN)
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        flow.approve_plan(self.harness())
        self.team.implementer.append(edit(("README.md", "# My app\n")))
        self.team.qa.append(QA_PASS)
        self.team.tester.append(self.scripted_tester("home.png"))
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.roles()[-3:], ["implementer", "qa", "tester"])
        task = self.harness().store.require_active()
        self.assertEqual((task.state, task.verified_by), (State.REVIEW_READY, "agent"))
        self.assertEqual(task.latest_receipt("device")["why"], "setting")  # type: ignore[index]
        again = flow.start_background(self.harness())
        self.assertFalse(again.ok, "this version was tried already")
        flow.run_pipeline(self.harness())
        self.assertEqual(self.roles().count("tester"), 1)


class CatalogTests(TempHomeTestCase):
    def test_every_tool_of_the_pinned_version_is_classified(self) -> None:
        server = find("agent-device")
        assert server is not None
        self.assertIn("agent-device@0.22.4", server.args)  # a new version needs a new review
        fixture = Path(__file__).parent / "fixtures" / "agent-device-0.22.4-tools.json"
        names = json.loads(fixture.read_text(encoding="utf-8"))
        groups = (server.read_tools, server.device_tools, frozenset(server.ask_tools))
        self.assertEqual(sorted(frozenset().union(*groups)), sorted(names))
        self.assertEqual(sum(len(group) for group in groups), len(names), "no tool in two lists")
        self.assertEqual(server.agent_tools, server.read_tools, "agents only read by themselves")
        self.assertIn(("AGENT_DEVICE_NO_UPDATE_NOTIFIER", "1"), server.env)
        self.assertEqual(server.platforms, ("android", "ios", "kmp", "flutter", "react-native"))


class SettingsTests(TempHomeTestCase):
    def test_the_tester_uses_the_qa_settings(self) -> None:
        cfg = deep_merge(DEFAULT_GLOBAL, {"models": {"claude": {"qa": {"M": "opus"}}}})
        self.assertEqual(model_for(cfg, "claude", "tester", "M"), "opus")
        registry = {name: ClaudeProvider() for name in ("claude", "codex", "agy")}
        order, notes = candidates(
            "tester",
            cfg,
            registry,  # type: ignore[arg-type]
            Health(),
            check_installed=False,
            only=frozenset({"claude", "agy"}),
            only_why="agent-device is not set up for it",
        )
        self.assertEqual(order, ["claude", "agy"])
        self.assertEqual(notes, ["codex: agent-device is not set up for it"])

    def test_session_minutes(self) -> None:
        good = deep_merge(deep_merge(DEFAULT_GLOBAL, DEFAULT_PROJECT), {})
        self.assertEqual(good["device"]["session_minutes"], 30)
        self.assertFalse([p for p in validate(good) if "session_minutes" in p])
        for bad in (0, 500, "30", True):
            cfg = deep_merge(good, {"device": {"session_minutes": bad}})
            self.assertIn(
                "device.session_minutes must be a whole number from 1 to 120", validate(cfg)
            )

    def test_doctor_line(self) -> None:
        root = make_repo(self.tmp / "app")
        self.assertEqual(device_test_checks(root, {"device": {"tester": "user"}}), [])
        [missing] = device_test_checks(root, {"device": {"tester": "agent"}})
        self.assertFalse(missing.ok)
        self.assertEqual(missing.fix, "mobile-harness mcp add agent-device")
        (root / ".mcp.json").write_text(json.dumps(AGENT_DEVICE), encoding="utf-8")
        [ready] = device_test_checks(root, {"device": {"tester": "user"}})
        self.assertEqual(
            ready.render(),
            "✓ device test: you; an agent only when you ask for it (agent-device for claude)",
        )


class CliTests(DeviceFlowCase):
    def run_cli(self, *argv: str, stdin: str = "") -> tuple[int, str]:
        out = io.StringIO()
        old = os.getcwd()
        os.chdir(self.root)
        try:
            with (
                mock.patch("sys.stdin", io.StringIO(stdin)),
                redirect_stdout(out),
                redirect_stderr(io.StringIO()),
            ):
                code = cli.main(list(argv))
        finally:
            os.chdir(old)
        return code, out.getvalue()

    def test_device_test_command(self) -> None:
        self.finished()
        code, out = self.run_cli("task", "device-test", "--note", "-", stdin="Try the switch\n")
        self.assertEqual(code, 0, out)
        self.assertIn("An agent will try task", out)
        task = self.harness().store.require_active()
        self.assertEqual(task.device_request["note"], "Try the switch")  # type: ignore[index]
        code, out = self.run_cli("task", "device-test", "--stop")
        self.assertEqual(code, 0, out)
        code, out = self.run_cli("task", "show", "device")
        self.assertIn("stopped by you", out)
        code, _ = self.run_cli("task", "device-test", "--stop")
        self.assertNotEqual(code, 0)
