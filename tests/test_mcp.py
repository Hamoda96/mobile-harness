"""MCP servers: the catalog, writing each CLI's config, the guard's rules and the CLI."""

from __future__ import annotations

import io
import json
import os
import tomllib
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from mobile_harness import mcp
from mobile_harness.cli import main
from mobile_harness.guard import hook, mcp_rules
from mobile_harness.guard.policy import Policy, Verdict
from mobile_harness.mcp import catalog
from mobile_harness.providers.base import AgentCall
from mobile_harness.providers.claude import ClaudeProvider

from .helpers import TempHomeTestCase, git, make_repo

ALL = ["claude", "codex", "agy"]
BUILD = catalog.BY_NAME["MobileBuildMCP"]
DOCS = catalog.BY_NAME["kotlinlang"]


def status(root: Path) -> str:
    return git(root, "status", "--porcelain", "--untracked-files=all")


class CatalogTests(TempHomeTestCase):
    def test_each_cli_gets_its_own_shape(self) -> None:
        self.assertEqual(DOCS.entry("claude"), {"type": "http", "url": DOCS.url})
        self.assertEqual(DOCS.entry("codex"), {"url": DOCS.url})
        self.assertEqual(DOCS.entry("agy"), {"serverUrl": DOCS.url})
        claude = BUILD.entry("claude")
        self.assertEqual(claude["command"], "npx")
        self.assertIn("mobilebuildmcp@2.7.1", claude["args"])  # pinned, never @latest
        self.assertEqual(claude["env"], {"MOBILEBUILDMCP_SENTRY_DISABLED": "true"})
        self.assertNotIn("tool_timeout_sec", claude)
        self.assertEqual(BUILD.entry("codex")["tool_timeout_sec"], 600)

    def test_names_match_the_publishers_docs(self) -> None:
        self.assertIs(catalog.find("xcodebuildmcp"), BUILD)
        self.assertIs(catalog.find("MOBILEBUILDMCP"), BUILD)
        self.assertIs(catalog.find("kotlin-docs"), DOCS)
        self.assertIsNone(catalog.find("something-else"))
        names = [n.lower() for s in catalog.SERVERS for n in s.names()]
        self.assertEqual(len(names), len(set(names)))

    def test_tool_lists_do_not_overlap(self) -> None:
        for server in catalog.SERVERS:
            self.assertFalse(server.device_tools & server.agent_tools, server.name)
            self.assertFalse(server.device_tools & server.read_tools, server.name)
            self.assertLessEqual(server.read_tools, server.agent_tools or server.read_tools)


class WriteTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")

    def read(self, rel: str) -> str:
        return (self.root / rel).read_text(encoding="utf-8")

    def add(self, *servers: catalog.Server, providers: list[str] | None = None) -> list[mcp.Change]:
        changes = mcp.plan(self.root, list(servers), [], providers or ALL)
        mcp.apply(self.root, changes)
        return changes

    def test_adds_one_definition_to_every_cli(self) -> None:
        changes = self.add(BUILD, DOCS)
        self.assertEqual([c.cli for c in changes], ALL)
        claude = json.loads(self.read(".mcp.json"))["mcpServers"]
        self.assertEqual(sorted(claude), ["MobileBuildMCP", "kotlinlang"])
        agy = json.loads(self.read(".agents/mcp_config.json"))["mcpServers"]
        self.assertEqual(agy["kotlinlang"], {"serverUrl": DOCS.url})
        codex = tomllib.loads(self.read(".codex/config.toml"))["mcp_servers"]
        self.assertEqual(codex["MobileBuildMCP"]["env"]["MOBILEBUILDMCP_SENTRY_DISABLED"], "true")
        self.assertEqual(codex["kotlinlang"], {"url": DOCS.url})
        self.assertEqual(status(self.root), "")  # new files stay out of git
        self.assertEqual(sorted(mcp.managed(self.root)), sorted(ALL))
        self.assertEqual(mcp.plan(self.root, [BUILD, DOCS], [], ALL), [])  # nothing left to do

    def test_agents_md_names_them(self) -> None:
        self.assertEqual(mcp.rules_note(self.root), "")
        self.add(DOCS, providers=["claude"])
        self.assertIn("MCP servers for this project: kotlinlang.", mcp.rules_note(self.root))
        self.assertIn("ask the user first", mcp.rules_note(self.root))

    def test_only_the_allowed_clis(self) -> None:
        self.add(BUILD, providers=["codex"])
        self.assertTrue((self.root / ".codex/config.toml").exists())
        self.assertFalse((self.root / ".mcp.json").exists())
        self.assertFalse((self.root / ".agents").exists())

    def test_keeps_your_servers_and_your_formatting(self) -> None:
        mine = {"mcpServers": {"figma": {"type": "http", "url": "https://x.example/mcp"}}}
        (self.root / ".mcp.json").write_text(json.dumps(mine, indent=4) + "\n", encoding="utf-8")
        git(self.root, "add", ".mcp.json")
        git(self.root, "commit", "-q", "-m", "mcp")
        [change] = self.add(DOCS, providers=["claude"])
        self.assertTrue(change.tracked)
        self.assertIn('        "figma": {', self.read(".mcp.json"))  # four spaces kept
        self.assertEqual(
            sorted(json.loads(self.read(".mcp.json"))["mcpServers"]), ["figma", "kotlinlang"]
        )
        backups = list((self.root / ".mobile-harness/backups").glob("mcp-*/.mcp.json"))
        self.assertEqual(len(backups), 1)
        self.assertIn('+        "kotlinlang": {', change.diff())
        mcp.apply(self.root, mcp.plan(self.root, [], ["kotlinlang"], ["claude"]))
        self.assertEqual(status(self.root), "")  # your file is back, byte for byte
        compact = '{"mcpServers": {"figma": {"type": "http", "url": "u"}}}'
        (self.root / ".mcp.json").write_text(compact, encoding="utf-8")
        self.add(DOCS, providers=["claude"])
        self.assertEqual(mcp.remove_all(self.root), [".mcp.json"])
        self.assertEqual(self.read(".mcp.json"), compact)

    def test_a_server_you_already_have_is_left_alone(self) -> None:
        mine = {"mcpServers": {"XcodeBuildMCP": {"command": "npx", "args": ["xcodebuildmcp"]}}}
        (self.root / ".mcp.json").write_text(json.dumps(mine), encoding="utf-8")
        changes = mcp.plan(self.root, [BUILD], [], ["claude"])
        self.assertEqual(changes, [])
        (self.root / ".mcp.json").write_text("{}", encoding="utf-8")
        [change] = mcp.plan(self.root, [BUILD], [], ["claude"])
        self.assertEqual(change.added, ["MobileBuildMCP"])

    def test_skips_report_your_own_name(self) -> None:
        mine = {"mcpServers": {"xcodebuildmcp": {"command": "x"}, "other": {"command": "y"}}}
        (self.root / ".mcp.json").write_text(json.dumps(mine), encoding="utf-8")
        [change] = mcp.plan(self.root, [BUILD, DOCS], [], ["claude"])
        self.assertEqual(change.skipped, ["MobileBuildMCP (yours: xcodebuildmcp)"])
        self.assertEqual(change.added, ["kotlinlang"])

    def test_an_entry_you_changed_becomes_yours(self) -> None:
        self.add(BUILD, providers=["claude"])
        data = json.loads(self.read(".mcp.json"))
        data["mcpServers"]["MobileBuildMCP"]["args"].append("--verbose")
        (self.root / ".mcp.json").write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(mcp.plan(self.root, [], ["MobileBuildMCP"], ["claude"]), [])
        self.assertEqual(mcp.remove_all(self.root), [])
        self.assertIn("--verbose", self.read(".mcp.json"))

    def test_remove_deletes_the_files_it_created(self) -> None:
        self.add(BUILD)
        changes = mcp.plan(self.root, [], ["MobileBuildMCP"], ALL)
        self.assertEqual([c.removed for c in changes], [["MobileBuildMCP"]] * 3)
        mcp.apply(self.root, changes)
        self.assertFalse((self.root / ".mcp.json").exists())
        self.assertFalse((self.root / ".codex").exists())
        self.assertFalse((self.root / ".agents").exists())
        self.assertEqual(mcp.managed(self.root), {})

    def test_codex_block_keeps_your_settings(self) -> None:
        original = (
            'model = "gpt-5.5"\n\n[mcp_servers.zoho]\ncommand = "zoho-mcp"\n\n'
            '[projects."/x"]\ntrust_level = "trusted"\n'
        )
        (self.root / ".codex").mkdir()
        (self.root / ".codex/config.toml").write_text(original, encoding="utf-8")
        self.add(BUILD, DOCS, providers=["codex"])
        text = self.read(".codex/config.toml")
        self.assertTrue(text.startswith(original))
        self.assertIn(mcp.BEGIN, text)
        data = tomllib.loads(text)
        self.assertEqual(data["model"], "gpt-5.5")
        self.assertEqual(sorted(data["mcp_servers"]), ["MobileBuildMCP", "kotlinlang", "zoho"])
        self.assertEqual(mcp.plan(self.root, [BUILD, DOCS], [], ["codex"]), [])
        self.assertEqual(mcp.remove_all(self.root), [".codex/config.toml"])
        self.assertEqual(self.read(".codex/config.toml"), original)

    def test_codex_server_you_named_the_same_wins(self) -> None:
        (self.root / ".codex").mkdir()
        mine = '[mcp_servers.MobileBuildMCP]\ncommand = "my-build"\n'
        (self.root / ".codex/config.toml").write_text(mine, encoding="utf-8")
        self.assertEqual(mcp.plan(self.root, [BUILD], [], ["codex"]), [])

    def test_refuses_files_it_cannot_read_safely(self) -> None:
        (self.root / ".mcp.json").write_text("{not json", encoding="utf-8")
        with self.assertRaisesRegex(mcp.McpError, "not valid JSON"):
            mcp.plan(self.root, [DOCS], [], ["claude"])
        (self.root / ".mcp.json").write_text('{"mcpServers": []}', encoding="utf-8")
        with self.assertRaisesRegex(mcp.McpError, "expected shape"):
            mcp.plan(self.root, [DOCS], [], ["claude"])
        (self.root / ".codex").mkdir()
        (self.root / ".codex/config.toml").write_text("model = \n", encoding="utf-8")
        with self.assertRaisesRegex(mcp.McpError, "not valid TOML"):
            mcp.plan(self.root, [DOCS], [], ["codex"])
        # Servers in an inline table cannot be extended with a [mcp_servers.x] table.
        inline = 'mcp_servers = { zoho = { command = "z" } }\n'
        (self.root / ".codex/config.toml").write_text(inline, encoding="utf-8")
        with self.assertRaisesRegex(mcp.McpError, "not valid TOML"):
            mcp.plan(self.root, [DOCS], [], ["codex"])

    def test_claude_team_agents_get_the_safe_tools(self) -> None:
        mine = {"mcpServers": {"XcodeBuildMCP": {"command": "x"}, "kotlinlang": {"url": "u"}}}
        (self.root / ".mcp.json").write_text(json.dumps(mine), encoding="utf-8")
        writer = mcp.claude_agent_tools(self.root, write=True)
        reader = mcp.claude_agent_tools(self.root, write=False)
        self.assertIn("mcp__XcodeBuildMCP__build_sim", writer)
        self.assertNotIn("mcp__XcodeBuildMCP__build_sim", reader)
        self.assertIn("mcp__XcodeBuildMCP__list_sims", reader)
        self.assertIn("mcp__kotlinlang", reader)
        self.assertFalse([t for t in writer if t.endswith(("__tap", "__launch_app_sim"))])
        call = AgentCall("qa", "p", self.root, self.tmp, allowed_tools=tuple(reader))
        argv, _ = ClaudeProvider().command(call, "claude")
        allowed = next(a for a in argv if a.startswith("--allowedTools="))
        self.assertIn("mcp__kotlinlang", allowed)
        self.assertIn("Bash(git status *)", allowed)


class DoctorTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")
        needs = mock.patch.object(mcp, "missing_needs", return_value=[])
        needs.start()
        self.addCleanup(needs.stop)
        trust = mock.patch.object(mcp, "codex_trusted", return_value=None)
        trust.start()
        self.addCleanup(trust.stop)

    def test_lines(self) -> None:
        lines = mcp.doctor_lines(self.root, ["ios"], ALL)
        self.assertEqual(
            lines, [(None, "recommended, not added: MobileBuildMCP, agent-device", mock.ANY)]
        )
        mcp.apply(self.root, mcp.plan(self.root, [BUILD], [], ALL))
        (self.root / ".mcp.json").write_text("{}", encoding="utf-8")  # another tool rewrote it
        lines = mcp.doctor_lines(self.root, ["ios"], ALL)
        self.assertEqual(lines[0][0], False)
        self.assertIn("MobileBuildMCP is gone from .mcp.json", lines[0][1])
        self.assertIn((True, "added for claude, codex, agy: MobileBuildMCP", ""), lines)
        self.assertTrue(any("trust" in detail for _, detail, _ in lines))


class CodexTrustTests(TempHomeTestCase):
    def test_reads_the_projects_table(self) -> None:
        root = make_repo(self.tmp / "app")
        home = self.tmp / "home-dir"
        (home / ".codex").mkdir(parents=True)
        self.assertIsNone(mcp.codex_trusted(root, home))
        config = home / ".codex/config.toml"
        key = json.dumps(str(root.resolve()))  # a TOML string, backslashes escaped
        config.write_text(f'[projects.{key}]\ntrust_level = "trusted"\n', encoding="utf-8")
        self.assertTrue(mcp.codex_trusted(root, home))
        config.write_text(f'[projects.{key}]\ntrust_level = "untrusted"\n', encoding="utf-8")
        self.assertFalse(mcp.codex_trusted(root, home))


class GuardTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")

    def verdict(self, tool: str, role: str = "lead") -> Verdict:
        return Policy(self.root, {}, role).check_mcp(tool).verdict

    def test_names_from_each_cli(self) -> None:
        tool = mcp_rules.parse("mcp__MobileBuildMCP__build_run_sim")
        self.assertEqual(
            (tool.server, tool.tool, tool.known), ("MobileBuildMCP", "build_run_sim", BUILD)
        )
        tool = mcp_rules.parse("mcp_MobileBuildMCP_launch_app_sim")  # Antigravity, eager
        self.assertEqual((tool.server, tool.tool), ("MobileBuildMCP", "launch_app_sim"))
        tool = mcp_rules.parse("mcp_unknown_server_tool")
        self.assertEqual((tool.server, tool.tool, tool.known), ("", "unknown_server_tool", None))
        self.assertEqual(
            mcp_rules.words("DeviceInteractionInstallAndRun"),
            ("device", "interaction", "install", "and", "run"),
        )
        self.assertEqual(mcp_rules.words("XcodeLS"), ("xcode", "ls"))

    def test_devices_and_simulators_ask(self) -> None:
        for tool in (
            "mcp__MobileBuildMCP__tap",
            "mcp__MobileBuildMCP__build_run_sim",
            "mcp__MobileBuildMCP__screenshot",
            "mcp__MobileBuildMCP__erase_sims",
            "mcp__xcode__RunProject",
            "mcp__mobile__mobile_take_screenshot",
            "mcp__maestro__launch_app",
            "mcp__other__tap_on_element",
        ):
            self.assertEqual(self.verdict(tool), Verdict.ASK, tool)
            self.assertEqual(self.verdict(tool, "implementer"), Verdict.ASK, tool)

    def test_building_and_reading_are_allowed(self) -> None:
        for tool in (
            "mcp__MobileBuildMCP__build_sim",
            "mcp__MobileBuildMCP__test_sim",
            "mcp__MobileBuildMCP__list_sims",
            "mcp__xcode__BuildProject",
            "mcp__xcode__GetBuildLog",
            "mcp__kotlinlang__search_docs",
            "mcp__dart__analyze",
            "mcp__mobile__mobile_list_available_devices",
        ):
            self.assertEqual(self.verdict(tool, "implementer"), Verdict.ALLOW, tool)

    def test_read_only_roles_only_read(self) -> None:
        for role in ("planner", "qa"):
            self.assertEqual(self.verdict("mcp__MobileBuildMCP__build_sim", role), Verdict.DENY)
            self.assertEqual(self.verdict("mcp__MobileBuildMCP__tap", role), Verdict.DENY)
            self.assertEqual(self.verdict("mcp__xcode__XcodeUpdate", role), Verdict.DENY)
            self.assertEqual(self.verdict("mcp__unknown__do_magic", role), Verdict.DENY)
            self.assertEqual(self.verdict("mcp__MobileBuildMCP__list_sims", role), Verdict.ALLOW)
            self.assertEqual(self.verdict("mcp__kotlinlang__get_page", role), Verdict.ALLOW)
            self.assertEqual(self.verdict("mcp__xcode__XcodeRead", role), Verdict.ALLOW)

    def test_changes_elsewhere_ask(self) -> None:
        self.assertEqual(self.verdict("mcp__firebase__deploy"), Verdict.ASK)
        self.assertEqual(self.verdict("mcp__zoho__create_item"), Verdict.ASK)  # a ticket
        self.assertEqual(self.verdict("mcp__linear__update_issue"), Verdict.ASK)
        self.assertEqual(self.verdict("mcp__slack__send_message"), Verdict.ASK)
        self.assertEqual(self.verdict("mcp__npm__install_package"), Verdict.ASK)
        self.assertEqual(self.verdict("mcp__MobileBuildMCP__scaffold_ios_project"), Verdict.ASK)
        self.assertEqual(self.verdict("mcp__xcode__AddEntitlement"), Verdict.ASK)
        # Xcode edits a local file through its own API: the path rules decide, not a yes.
        self.assertEqual(self.verdict("mcp__xcode__XcodeUpdate", "implementer"), Verdict.ALLOW)

    def test_dart_and_maestro_tools(self) -> None:
        for tool in ("mcp__dart__run_tests", "mcp__dart__dart_format", "mcp__dart__analyze_files"):
            self.assertEqual(self.verdict(tool, "implementer"), Verdict.ALLOW, tool)
        self.assertEqual(self.verdict("mcp__dart__analyze_files", "qa"), Verdict.ALLOW)
        self.assertEqual(self.verdict("mcp__dart__run_tests", "qa"), Verdict.DENY)
        for tool in (
            "mcp__dart__pub",  # a new package needs the user's OK
            "mcp__dart__launch_app",
            "mcp__dart__hot_reload",
            "mcp__maestro__run",
            "mcp__maestro__take_screenshot",
            "mcp__maestro__run_on_cloud",
        ):
            self.assertEqual(self.verdict(tool, "implementer"), Verdict.ASK, tool)
        self.assertEqual(self.verdict("mcp__maestro__cheat_sheet", "qa"), Verdict.ALLOW)
        dart = catalog.find("dart")
        assert dart is not None
        self.assertEqual(dict(dart.env)["DASH__SUPPRESS_ANALYTICS"], "true")
        self.assertEqual(dart.entry("claude")["args"], ["mcp-server"])

    def run_hook(self, event: dict, role: str = "lead") -> Verdict:
        policy = Policy(self.root, {}, role)
        return hook.decide(policy, hook.extract_actions(event), event).verdict

    def test_antigravity_calls_through_one_tool(self) -> None:
        event = {
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {"ServerName": "MobileBuildMCP", "ToolName": "tap", "Arguments": {}},
            }
        }
        self.assertEqual(hook.tool_call(event)[0], "mcp__MobileBuildMCP__tap")
        self.assertEqual(self.run_hook(event), Verdict.ASK)
        event["toolCall"]["args"]["ToolName"] = "list_sims"
        self.assertEqual(self.run_hook(event, "qa"), Verdict.ALLOW)
        event["toolCall"]["args"]["Arguments"] = json.dumps({"filePath": ".env"})
        self.assertEqual(self.run_hook(event, "qa"), Verdict.DENY)  # a secret, in any tool
        broken = {"toolCall": {"name": "call_mcp_tool", "args": {"Arguments": {}}}}
        self.assertEqual(self.run_hook(broken, "qa"), Verdict.DENY)  # unknown: not read-only

    def test_file_tools_follow_the_path_rules(self) -> None:
        def call(tool: str, path: str) -> dict:
            return {"tool_name": tool, "tool_input": {"filePath": path, "content": "x"}}

        self.assertEqual(
            self.run_hook(call("mcp__xcode__XcodeWrite", "App/A.swift"), "implementer"),
            Verdict.ALLOW,
        )
        self.assertEqual(
            self.run_hook(call("mcp__xcode__XcodeUpdate", ".mcp.json"), "implementer"),
            Verdict.DENY,
        )
        self.assertEqual(
            self.run_hook(call("mcp__xcode__XcodeWrite", "App.xcodeproj/project.pbxproj")),
            Verdict.DENY,
        )
        self.assertEqual(
            self.run_hook(call("mcp__xcode__XcodeRead", "App/A.swift"), "qa"), Verdict.ALLOW
        )

    def test_harness_command_asks(self) -> None:
        policy = Policy(self.root, {}, "lead")
        decision = policy.check_command("mobile-harness mcp add MobileBuildMCP --yes")
        self.assertEqual(decision.verdict, Verdict.ASK)
        self.assertEqual(policy.check_command("mobile-harness mcp list").verdict, Verdict.ALLOW)


class CliTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")
        (self.root / "App.xcodeproj").mkdir()
        (self.root / "App.xcodeproj/project.pbxproj").write_text("{}\n", encoding="utf-8")
        self.cwd = os.getcwd()
        os.chdir(self.root)

    def tearDown(self) -> None:
        os.chdir(self.cwd)  # Windows cannot delete the current folder
        super().tearDown()

    def run_cli(self, *args: str, needs: list[str] | None = None) -> tuple[int, str]:
        out = io.StringIO()
        with (
            redirect_stdout(out),
            mock.patch("sys.stdin.isatty", return_value=False),
            mock.patch.object(mcp, "missing_needs", return_value=needs or []),
            mock.patch.object(mcp, "codex_trusted", return_value=True),
        ):
            code = main(list(args))
        return code, out.getvalue()

    def test_list_add_check_remove(self) -> None:
        code, text = self.run_cli("mcp")
        self.assertEqual(code, 0)
        self.assertIn("MobileBuildMCP (Sentry, MIT)", text)
        self.assertIn("not added", text)
        code, text = self.run_cli("mcp", "add", "--recommended")
        self.assertEqual(code, 1)
        self.assertIn("Nothing changed. Add --yes to go ahead.", text)
        self.assertIn("mobilebuildmcp@2.7.1", text)  # the preview and the diff
        self.assertFalse((self.root / ".mcp.json").exists())
        code, text = self.run_cli("mcp", "add", "--recommended", "--yes")
        self.assertEqual(code, 0, text)
        self.assertIn("✓ .mcp.json: added MobileBuildMCP, added agent-device", text)
        self.assertIn("Start a new agent session", text)
        code, text = self.run_cli("mcp", "check")
        self.assertEqual(code, 0, text)
        self.assertIn("added for claude, codex, agy: MobileBuildMCP, agent-device", text)
        code, text = self.run_cli("mcp", "remove", "MobileBuildMCP", "agent-device", "--yes")
        self.assertEqual(code, 0, text)
        self.assertFalse((self.root / ".mcp.json").exists())

    def test_refusals(self) -> None:
        code, text = self.run_cli("mcp", "add", "some-server", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("Not in the catalog or your connections: some-server", text)
        code, text = self.run_cli("mcp", "remove", "kotlinlang", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("Not added by mobile-harness: kotlinlang", text)
        code, text = self.run_cli("mcp", "add", "MobileBuildMCP", "--yes", needs=["no Mac"])
        self.assertEqual(code, 1)
        self.assertIn("MobileBuildMCP: not added, no Mac.", text)
        self.assertFalse((self.root / ".mcp.json").exists())

    def test_uninstall_takes_them_out(self) -> None:
        self.run_cli("mcp", "add", "MobileBuildMCP", "--yes")
        code, text = self.run_cli("uninstall")
        self.assertEqual(code, 0)
        self.assertIn("removed the MCP servers mobile-harness added from .mcp.json", text)
        self.assertFalse((self.root / ".mcp.json").exists())


class WizardTests(TempHomeTestCase):
    def test_setup_offers_the_core_servers(self) -> None:
        from mobile_harness.setup import wizard
        from mobile_harness.setup.prompts import Prompter

        root = make_repo(self.tmp / "app")
        said: list[str] = []
        answers = iter(["n", "y"])
        prompter = Prompter(ask=lambda question: next(answers), say=said.append)
        cfg = {"project": {"platforms": ["ios"]}, "privacy": {"allowed_providers": ["claude"]}}
        with mock.patch.object(mcp, "missing_needs", return_value=[]):
            wizard._mcp(prompter, root, cfg)
            self.assertIn("Later: mobile-harness mcp add --recommended", said[-1])
            self.assertFalse((root / ".mcp.json").exists())
            wizard._mcp(prompter, root, cfg)
        self.assertIn("  .mcp.json: added MobileBuildMCP, agent-device", said)
        self.assertTrue((root / ".mcp.json").exists())
        said.clear()
        with mock.patch.object(mcp, "missing_needs", return_value=["it runs only on a Mac"]):
            wizard._mcp(prompter, make_repo(self.tmp / "other"), cfg)
        self.assertEqual(said, [])  # nothing to offer off a Mac


# Every tool of MobileBuildMCP 2.7.1 (manifests/tools in its repository at that version).
MOBILEBUILD_TOOLS = [
    "batch",
    "boot_sim",
    "build_device",
    "build_macos",
    "build_run_device",
    "build_run_macos",
    "build_run_sim",
    "build_sim",
    "button",
    "clean",
    "debug_attach_sim",
    "debug_breakpoint_add",
    "debug_breakpoint_remove",
    "debug_continue",
    "debug_detach",
    "debug_lldb_command",
    "debug_stack",
    "debug_variables",
    "discover_projs",
    "doctor",
    "drag",
    "erase_sims",
    "gesture",
    "get_app_bundle_id",
    "get_coverage_report",
    "get_device_app_path",
    "get_file_coverage",
    "get_mac_app_path",
    "get_mac_bundle_id",
    "get_sim_app_path",
    "install_app_device",
    "install_app_sim",
    "key_press",
    "key_sequence",
    "launch_app_device",
    "launch_app_sim",
    "launch_mac_app",
    "list_devices",
    "list_schemes",
    "list_sims",
    "long_press",
    "manage_workflows",
    "open_sim",
    "record_sim_video",
    "reset_sim_location",
    "scaffold_ios_project",
    "scaffold_macos_project",
    "screenshot",
    "session_clear_defaults",
    "session_set_defaults",
    "session_show_defaults",
    "session_use_defaults_profile",
    "set_sim_appearance",
    "set_sim_location",
    "show_build_settings",
    "sim_statusbar",
    "snapshot_ui",
    "stop_app_device",
    "stop_app_sim",
    "stop_mac_app",
    "swift_package_build",
    "swift_package_clean",
    "swift_package_list",
    "swift_package_run",
    "swift_package_stop",
    "swift_package_test",
    "swipe",
    "sync_xcode_defaults",
    "tap",
    "test_device",
    "test_macos",
    "test_sim",
    "toggle_connect_hardware_keyboard",
    "toggle_software_keyboard",
    "touch",
    "type_text",
    "wait_for_ui",
    "xcode_ide_call_tool",
    "xcode_ide_list_tools",
    "xcode_tools_bridge_disconnect",
    "xcode_tools_bridge_status",
    "xcode_tools_bridge_sync",
]


class MobileBuildToolsTests(TempHomeTestCase):
    def test_every_tool_of_the_pinned_version_is_classified(self) -> None:
        self.assertIn("mobilebuildmcp@2.7.1", BUILD.args)  # a new version needs a new review
        known = BUILD.read_tools | BUILD.agent_tools | BUILD.device_tools | set(BUILD.ask_tools)
        self.assertEqual(sorted(known), sorted(MOBILEBUILD_TOOLS))
