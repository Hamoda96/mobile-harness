"""Test accounts: passwords in the credential store, typed by the harness, never seen by agents."""

from __future__ import annotations

import io
import json
import os
import sys
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

import mobile_harness
from mobile_harness import cli, credstore, mcp, proc, testaccounts
from mobile_harness.core import device_session, flow
from mobile_harness.guard.policy import Policy, Verdict
from mobile_harness.mcp import client, server
from mobile_harness.testaccounts import TestAccount

from . import test_device_test as device_tests
from .helpers import TempHomeTestCase, make_repo
from .test_device_test import AGENT_DEVICE, answer

SECRET = "s3cret-Pa55!"
HARNESS = {"command": "mobile-harness", "args": ["mcp", "serve"]}
BOTH = {"mcpServers": {**AGENT_DEVICE["mcpServers"], "mobile-harness": HARNESS}}
TOOL = "mcp__mobile-harness__fill_test_account"


class FakeStore:
    """The system credential store, as a dict."""

    def __init__(self, stack: ExitStack) -> None:
        self.data: dict[str, str] = {}
        stack.enter_context(mock.patch.object(credstore, "backend", return_value="keychain"))
        stack.enter_context(mock.patch.object(credstore, "put", side_effect=self.put))
        stack.enter_context(mock.patch.object(credstore, "get", side_effect=self.data.get))
        stack.enter_context(mock.patch.object(credstore, "delete", side_effect=self.delete))

    def put(self, name: str, value: str) -> None:
        self.data[name] = value

    def delete(self, name: str) -> bool:
        return self.data.pop(name, None) is not None


class AccountsCase(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.store = FakeStore(stack)
        stack.enter_context(
            mock.patch.object(testaccounts.shutil, "which", return_value="/usr/bin/npx")
        )

    def add(self, name: str = "qa", password: str | None = SECRET, **kw: str) -> None:
        account = TestAccount(name, kw.get("username", f"{name}@example.com"), kw.get("note", ""))
        testaccounts.save(self.root, account, password)

    def session(self, platform: str = "android", device_id: str = "emulator-5554") -> None:
        device_session.start(
            self.root,
            "007-login",
            minutes=5,
            device="Pixel 8 (emulator-5554)",
            platform=platform,
            why="asked",
            evidence=self.root / ".mobile-harness" / "runs" / "007-login" / "evidence",
            device_id=device_id,
            agent_session=device_session.agent_session_name("007-login"),
        )


class StoreTests(AccountsCase):
    def test_the_password_goes_to_the_store_and_nowhere_else(self) -> None:
        self.add(note="A premium user on staging")
        self.assertEqual(
            testaccounts.load(self.root),
            [TestAccount("qa", "qa@example.com", "A premium user on staging")],
        )
        (name,) = self.store.data
        self.assertRegex(name, r"^test-account/[0-9a-f]{12}/qa$")
        self.assertEqual(self.store.data[name], SECRET)
        text = testaccounts.path(self.root).read_text(encoding="utf-8")
        self.assertNotIn(SECRET, text)
        self.assertEqual(testaccounts.password(self.root, "qa"), SECRET)
        lines = "\n".join(testaccounts.describe(self.root))
        self.assertIn("qa: qa@example.com (password saved). A premium user on staging", lines)
        self.assertNotIn(SECRET, lines)

    def test_changing_an_account_keeps_or_replaces_its_password(self) -> None:
        self.add()
        project = json.loads(testaccounts.path(self.root).read_text(encoding="utf-8"))["id"]
        self.add(password=None, username="new@example.com")
        self.assertEqual(testaccounts.find(self.root, "qa").username, "new@example.com")
        self.assertEqual(testaccounts.password(self.root, "qa"), SECRET)
        self.add(password="another-one")
        self.assertEqual(testaccounts.password(self.root, "qa"), "another-one")
        data = json.loads(testaccounts.path(self.root).read_text(encoding="utf-8"))
        self.assertEqual(data["id"], project, "the store key stays the same")

    def test_names_and_fields_are_checked(self) -> None:
        for name, username, note in (
            ("QA", "u", ""),
            ("qa user", "u", ""),
            ("-qa", "u", ""),
            ("qa", "", ""),
            ("qa", "two\nlines", ""),
            ("qa", "u", "two\nlines"),
        ):
            with self.assertRaises(testaccounts.AccountError, msg=(name, username, note)):
                testaccounts.save(self.root, TestAccount(name, username, note), SECRET)
        with self.assertRaises(testaccounts.AccountError):
            self.add(password="")
        self.assertEqual(self.store.data, {})
        self.assertFalse(testaccounts.path(self.root).exists())

    def test_removing_deletes_the_password(self) -> None:
        self.add()
        self.add("staff")
        self.assertTrue(testaccounts.remove(self.root, "qa"))
        self.assertFalse(testaccounts.remove(self.root, "qa"))
        self.assertEqual([a.name for a in testaccounts.load(self.root)], ["staff"])
        self.assertEqual(len(self.store.data), 1)
        self.assertEqual(testaccounts.remove_all(self.root), 1)
        self.assertEqual(self.store.data, {})
        self.assertFalse(testaccounts.path(self.root).exists())

    def test_a_broken_file_means_no_accounts(self) -> None:
        testaccounts.path(self.root).parent.mkdir(parents=True, exist_ok=True)
        testaccounts.path(self.root).write_text("{", encoding="utf-8")
        self.assertEqual(testaccounts.load(self.root), [])
        self.assertIsNone(testaccounts.password(self.root, "qa"))

    def test_scrub(self) -> None:
        self.add()
        self.add("pin", password="123")  # too short to search for
        data = {
            "summary": f"Logged in with {SECRET}.",
            "checks": [{"note": f"typed {SECRET} twice: {SECRET}", "n": 1}],
            "pin": "123",
        }
        clean = testaccounts.scrub(self.root, data)
        self.assertEqual(clean["summary"], "Logged in with [REDACTED].")
        self.assertEqual(clean["checks"][0], {"note": "typed [REDACTED] twice: [REDACTED]", "n": 1})
        self.assertEqual(clean["pin"], "123")

    def test_doctor_lines(self) -> None:
        self.assertEqual(testaccounts.status(self.root), [])
        self.add()
        testaccounts.save(self.root, TestAccount("staff", "staff@example.com"), None)
        lines = testaccounts.status(self.root)
        self.assertIn(
            (
                False,
                "staff: no password saved in the macOS keychain",
                "mobile-harness test-accounts add staff",
            ),
            lines,
        )
        self.assertIn((True, "qa (passwords in the macOS keychain)", ""), lines)
        self.assertEqual(lines[-1][2], "mobile-harness mcp add agent-device")
        (self.root / ".mcp.json").write_text(json.dumps(AGENT_DEVICE), encoding="utf-8")
        self.assertEqual(
            testaccounts.status(self.root)[-1],
            (
                None,
                "the tester cannot log in with claude: mobile-harness's own MCP server is not "
                "there",
                "mobile-harness mcp add mobile-harness",
            ),
        )
        (self.root / ".mcp.json").write_text(json.dumps(BOTH), encoding="utf-8")
        self.assertEqual(testaccounts.status(self.root)[-1][0], True)


class FillTests(AccountsCase):
    def setUp(self) -> None:
        super().setUp()
        self.calls: list[dict[str, Any]] = []
        self.output = proc.Result([], 0, '{"success":true}', "", 0.1)

    def run_agent_device(self, argv: list[str], **kw: Any) -> proc.Result:
        self.calls.append({"argv": argv, **kw})
        return self.output

    def fill(self, account: str = "qa", field: str = "password", target: str = "@e7") -> Any:
        return testaccounts.fill(self.root, account, field, target, self.run_agent_device)

    def test_only_during_a_device_test(self) -> None:
        self.add()
        ok, message = self.fill()
        self.assertFalse(ok)
        self.assertIn("No device test is running", message)
        self.assertEqual(self.calls, [])

    def test_the_harness_types_the_password_through_agent_device(self) -> None:
        self.add()
        self.session()
        ok, message = self.fill()
        self.assertTrue(ok, message)
        self.assertEqual(message, "Typed the password of test account qa into @e7.")
        (call,) = self.calls
        self.assertEqual(
            call["argv"],
            [
                "/usr/bin/npx",
                "-y",
                "agent-device@0.22.4",
                "fill",
                "@e7",
                "--text-stdin",
                "--json",
                "--session",
                "mobile-harness-007",
                "--platform",
                "android",
                "--serial",
                "emulator-5554",
            ],
        )
        self.assertEqual(call["input_text"], SECRET)
        self.assertEqual(call["env"], {"AGENT_DEVICE_NO_UPDATE_NOTIFIER": "1"})
        self.assertNotIn(SECRET, " ".join(call["argv"]))

    def test_the_user_name_and_ios(self) -> None:
        self.add()
        self.session("ios", "A1B2-C3D4")
        ok, message = self.fill(field="username", target="@e12")
        self.assertTrue(ok, message)
        self.assertEqual(message, "Typed the user name of test account qa into @e12.")
        self.assertEqual(self.calls[0]["input_text"], "qa@example.com")
        self.assertEqual(self.calls[0]["argv"][-4:], ["--platform", "ios", "--udid", "A1B2-C3D4"])

    def test_bad_requests_type_nothing(self) -> None:
        self.add()
        testaccounts.save(self.root, TestAccount("staff", "staff@example.com"), None)
        self.session()
        for args, expected in (
            (("qa", "password", 'id="password"'), "ref from your latest snapshot"),
            (("qa", "password", "@e7; rm -rf /"), "ref from your latest snapshot"),
            (("qa", "pin", "@e7"), 'field must be "username" or "password"'),
            (
                ("admin", "password", "@e7"),
                "No test account named 'admin'. Test accounts: qa, staff.",
            ),
            (("staff", "password", "@e7"), "mobile-harness test-accounts add staff"),
        ):
            ok, message = self.fill(*args)
            self.assertFalse(ok, args)
            self.assertIn(expected, message, args)
        self.assertEqual(self.calls, [])

    def test_an_old_session_without_its_device_types_nothing(self) -> None:
        self.add()
        self.session(device_id="")
        ok, message = self.fill()
        self.assertFalse(ok)
        self.assertIn("did not record its device", message)
        self.assertEqual(self.calls, [])

    def test_agent_devices_answer_never_holds_the_password(self) -> None:
        self.add()
        self.session()
        self.output = proc.Result(
            [], 1, "", f'{{"error":{{"code":"TEXT_INPUT_NOT_FOCUSED","text":"{SECRET}"}}}}', 0.1
        )
        ok, message = self.fill()
        self.assertFalse(ok)
        self.assertIn("TEXT_INPUT_NOT_FOCUSED", message)
        self.assertNotIn(SECRET, message)
        self.assertIn("[REDACTED]", message)

    def test_no_node(self) -> None:
        self.add()
        self.session()
        with mock.patch.object(testaccounts.shutil, "which", return_value=None):
            ok, message = self.fill()
        self.assertFalse(ok)
        self.assertIn("Node.js", message)


class ServerTests(AccountsCase):
    def call(self, method: str, params: dict[str, Any] | None = None, **kw: Any) -> Any:
        message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        return server.handle(message, self.root, **kw)

    def test_initialize_and_list(self) -> None:
        answer_ = self.call("initialize", {"protocolVersion": "2025-06-18"})["result"]
        self.assertEqual(answer_["protocolVersion"], "2025-06-18")
        self.assertEqual(answer_["serverInfo"]["name"], "mobile-harness")
        later = self.call("initialize", {"protocolVersion": "2099-01-01"})["result"]
        self.assertEqual(later["protocolVersion"], server.PROTOCOL_VERSIONS[0])
        tools = self.call("tools/list")["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["fill_test_account"])
        schema = tools[0]["inputSchema"]
        self.assertEqual(schema["required"], ["account", "field", "target"])
        self.assertEqual(self.call("ping")["result"], {})
        self.assertEqual(self.call("resources/list")["error"]["code"], -32601)
        self.assertIsNone(server.handle({"jsonrpc": "2.0", "method": "initialized"}, self.root))

    def test_a_call_answers_with_text_and_never_raises(self) -> None:
        seen: list[tuple[Any, ...]] = []

        def fill(*args: Any) -> tuple[bool, str]:
            seen.append(args)
            return True, "Typed the password of test account qa into @e7."

        params = {
            "name": "fill_test_account",
            "arguments": {"account": "qa", "field": "password", "target": "@e7"},
        }
        result = self.call("tools/call", params, fill=fill)["result"]
        self.assertEqual(seen, [(self.root, "qa", "password", "@e7")])
        self.assertFalse(result["isError"])
        self.assertEqual(
            result["content"][0]["text"], "Typed the password of test account qa into @e7."
        )

        def broken(*args: Any) -> tuple[bool, str]:
            raise RuntimeError(f"boom {SECRET}")

        result = self.call("tools/call", params, fill=broken)["result"]
        self.assertTrue(result["isError"])
        self.assertNotIn(SECRET, result["content"][0]["text"])
        unknown = self.call("tools/call", {"name": "fill"})
        self.assertEqual(unknown["error"]["code"], -32602)

    def test_serve_over_streams(self) -> None:
        lines = [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            "not json",
            "",
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        ]
        out = io.StringIO()
        self.assertEqual(server.serve(io.StringIO("\n".join(lines) + "\n"), out, self.root), 0)
        answers = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([a.get("id") for a in answers], [1, None, 2])
        self.assertEqual(answers[1]["error"]["code"], -32700)

    def test_a_real_process_answers_the_mcp_client(self) -> None:
        src = str(Path(mobile_harness.__file__).resolve().parents[1])
        env = {**os.environ, "PYTHONPATH": src + os.pathsep + os.environ.get("PYTHONPATH", "")}
        probe = client.probe([sys.executable, "-m", "mobile_harness", "mcp", "serve"], env=env)
        self.assertTrue(probe.ok, probe.problem)
        self.assertEqual(probe.tools, ["fill_test_account"])
        self.assertEqual(probe.server, f"mobile-harness {mobile_harness.__version__}")

    def test_the_root(self) -> None:
        self.assertEqual(
            server.project_root({"MOBILE_HARNESS_ROOT": str(self.root)}), self.root.resolve()
        )


class GuardTests(AccountsCase):
    def verdict(self, command: str, role: str = "lead") -> Verdict:
        return Policy(self.root, {}, role, "007-login").check_command(command).verdict

    def test_commands(self) -> None:
        self.assertEqual(self.verdict("mobile-harness test-accounts"), Verdict.ALLOW)
        self.assertEqual(self.verdict("mobile-harness test-accounts list"), Verdict.ALLOW)
        for command in ("mobile-harness test-accounts add qa", "mh test-account add qa"):
            decision = Policy(self.root, {}).check_command(command)
            self.assertEqual(decision.verdict, Verdict.DENY, command)
            self.assertIn("own terminal", decision.reason)
        self.assertEqual(self.verdict("mobile-harness test-accounts remove qa"), Verdict.ASK)
        for role in ("lead", "tester", "qa", "implementer"):
            self.assertEqual(self.verdict("mobile-harness mcp serve", role), Verdict.DENY, role)
        for role in ("tester", "qa"):
            self.assertEqual(self.verdict("mobile-harness test-accounts", role), Verdict.DENY)

    def test_only_the_tester_in_its_test_uses_the_tool(self) -> None:
        def check(role: str, task: str | None = "007-login") -> Verdict:
            args = {"account": "qa", "field": "password", "target": "@e7"}
            return Policy(self.root, {}, role, task).check_mcp(TOOL, args).verdict

        for role in ("tester", "lead", "qa", "implementer"):
            self.assertEqual(check(role), Verdict.DENY, role)
        self.session()
        self.assertEqual(check("tester"), Verdict.ALLOW)
        self.assertEqual(check("tester", "008-other"), Verdict.DENY)
        for role in ("lead", "qa", "planner", "implementer"):
            self.assertEqual(check(role), Verdict.DENY, role)

    def test_claude_lets_the_tester_call_it(self) -> None:
        (self.root / ".mcp.json").write_text(json.dumps(BOTH), encoding="utf-8")
        self.assertIn(TOOL, mcp.claude_agent_tools(self.root, False, device=True))
        self.assertNotIn(TOOL, mcp.claude_agent_tools(self.root, False))
        self.assertNotIn(TOOL, mcp.claude_agent_tools(self.root, True))


class CliTests(AccountsCase):
    def setUp(self) -> None:
        super().setUp()
        from mobile_harness import config
        from mobile_harness.config.schema import DEFAULT_PROJECT
        from mobile_harness.paths import ProjectPaths

        config.save_project(DEFAULT_PROJECT, ProjectPaths(self.root).ensure())
        self.cwd = os.getcwd()
        os.chdir(self.root)

    def tearDown(self) -> None:
        os.chdir(self.cwd)  # Windows cannot delete the current folder
        super().tearDown()

    def run_cli(
        self, *argv: str, answers: tuple[str, ...] = (), tty: bool = True
    ) -> tuple[int, str]:
        given = list(answers)
        out = io.StringIO()
        with (
            mock.patch("sys.stdin.isatty", return_value=tty),
            mock.patch("builtins.input", side_effect=lambda _: given.pop(0)),
            mock.patch.object(cli, "_hidden", side_effect=lambda _: given.pop(0)),
            redirect_stdout(out),
        ):
            code = cli.main(list(argv))
        return code, out.getvalue()

    def test_add_list_remove(self) -> None:
        code, text = self.run_cli("test-accounts")
        self.assertEqual(code, 0)
        self.assertIn("No test accounts", text)
        code, text = self.run_cli("test-accounts", "add", "qa", tty=False)
        self.assertEqual(code, 1)
        self.assertIn("own terminal", text)
        (self.root / ".mcp.json").write_text(json.dumps(AGENT_DEVICE), encoding="utf-8")
        code, text = self.run_cli(
            "test-accounts", "add", "qa", answers=("qa@example.com", "staging", SECRET, "y")
        )
        self.assertEqual(code, 0, text)
        self.assertIn("✓ Saved qa (qa@example.com); its password is in the macOS keychain.", text)
        self.assertIn("✓ .mcp.json: added mobile-harness", text)
        self.assertNotIn(SECRET, text)
        servers = json.loads((self.root / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
        self.assertEqual(servers["mobile-harness"], HARNESS)
        code, text = self.run_cli(
            "test-account", "add", "qa", "--note", "premium", answers=("", "")
        )
        self.assertEqual(code, 0, text)
        self.assertEqual(testaccounts.password(self.root, "qa"), SECRET, "Enter keeps it")
        self.assertEqual(testaccounts.find(self.root, "qa").note, "premium")
        code, text = self.run_cli("test-accounts", "list")
        self.assertIn("qa: qa@example.com (password saved). premium", text)
        code, text = self.run_cli("test-accounts", "remove", "qa")
        self.assertEqual(code, 0)
        self.assertEqual(self.store.data, {})

    def test_an_empty_password_saves_nothing(self) -> None:
        code, text = self.run_cli("test-accounts", "add", "qa", answers=("u", "", ""))
        self.assertEqual(code, 1)
        self.assertIn("the password is empty", text)
        self.assertEqual(testaccounts.load(self.root), [])


class WizardTests(AccountsCase):
    def setup_step(self, *answers: str) -> list[str]:
        from mobile_harness.setup import wizard
        from mobile_harness.setup.prompts import Prompter

        given = list(answers)
        said: list[str] = []
        wizard._test_accounts(Prompter(ask=lambda _: given.pop(0), say=said.append), self.root)
        self.assertEqual(given, [], "every answer was asked for")
        return said

    def test_only_when_agents_can_test_on_a_device(self) -> None:
        self.assertEqual(self.setup_step(), [])

    def test_setup_saves_the_account_and_adds_the_server(self) -> None:
        (self.root / ".mcp.json").write_text(json.dumps(AGENT_DEVICE), encoding="utf-8")
        said = self.setup_step("y", "", "qa@example.com", "premium", SECRET)
        self.assertIn("Saved qa; its password is in the macOS keychain.", said)
        self.assertIn("  .mcp.json: added mobile-harness (it types the password)", said)
        self.assertEqual(testaccounts.password(self.root, "qa"), SECRET)
        self.assertEqual(
            self.setup_step(),
            [
                "Test accounts (passwords in the macOS keychain):\n"
                "  qa: qa@example.com (password saved). premium"
            ],
        )

    def test_saying_no(self) -> None:
        (self.root / ".mcp.json").write_text(json.dumps(AGENT_DEVICE), encoding="utf-8")
        self.assertEqual(self.setup_step("n"), [])
        self.assertEqual(testaccounts.load(self.root), [])


class TesterFlowTests(device_tests.DeviceFlowCase):
    def setUp(self) -> None:
        super().setUp()
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.store = FakeStore(stack)

    def test_the_tester_is_told_how_to_log_in_and_its_answer_is_scrubbed(self) -> None:
        (self.root / ".mcp.json").write_text(json.dumps(BOTH), encoding="utf-8")
        self.commit()
        testaccounts.save(self.root, TestAccount("qa", "qa@example.com", "premium"), SECRET)
        self.finished()
        self.assertTrue(flow.request_device_test(self.harness(), "Log in, then settings").ok)

        def run(root: Path) -> dict[str, Any]:
            session = device_session.current(root)
            assert session is not None
            self.assertEqual(session.device_id, "emulator-5554")
            self.assertEqual(session.agent_session, device_session.agent_session_name(session.task))
            shot = Path(session.evidence) / "home.png"
            shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 64)
            return {**answer([str(shot)]), "summary": f"Logged in as qa with {SECRET}."}

        self.team.tester.append(run)
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        prompt = self.team.prompts["tester"][-1]
        self.assertIn("## Test accounts", prompt)
        self.assertIn("- qa: user name qa@example.com. premium", prompt)
        self.assertIn("`fill_test_account` tool (server mobile-harness)", prompt)
        self.assertNotIn(SECRET, prompt)
        h = self.harness()
        saved = h.load_json(h.store.require_active(), "device-test.json")
        self.assertEqual(saved["summary"], "Logged in as qa with [REDACTED].")
        self.assertNotIn(SECRET, json.dumps(saved))

    def test_without_the_harness_server_the_tester_stops_at_the_login(self) -> None:
        testaccounts.save(self.root, TestAccount("qa", "qa@example.com"), SECRET)
        self.finished()
        self.assertTrue(flow.request_device_test(self.harness()).ok)
        self.team.tester.append(self.scripted_tester("home.png"))
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        prompt = self.team.prompts["tester"][-1]
        self.assertIn("the tool that types them is not set up for you", prompt)
        self.assertNotIn("qa@example.com", prompt)

    def test_no_accounts_no_section(self) -> None:
        self.finished()
        self.assertTrue(flow.request_device_test(self.harness()).ok)
        self.team.tester.append(self.scripted_tester("home.png"))
        self.assertTrue(flow.run_pipeline(self.harness()).ok)
        self.assertNotIn("## Test accounts", self.team.prompts["tester"][-1])
