"""Tests for `harness connect` and dynamic `harness <service>` shortcuts."""

from __future__ import annotations

import io
import os
from contextlib import redirect_stdout
from unittest import mock

from mobile_harness import accounts, cli, config, mcp
from mobile_harness.config.schema import DEFAULT_GLOBAL, DEFAULT_PROJECT, deep_merge
from mobile_harness.core import flow
from mobile_harness.core.tasks import Size, TaskType
from mobile_harness.guard.policy import Policy, Verdict
from mobile_harness.mcp import connect
from mobile_harness.paths import ProjectPaths
from mobile_harness.setup.prompts import Prompter

from .helpers import TempHomeTestCase, git, make_repo


class ConnectTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "ops-app")
        git(self.root, "config", "user.email", "default@example.com")
        git(self.root, "config", "user.name", "Default")
        (self.root / "README.md").write_text("# App\n", encoding="utf-8")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "init")

        self.paths = ProjectPaths(self.root).ensure()
        global_cfg = deep_merge(
            DEFAULT_GLOBAL,
            {
                "accounts": {
                    "personal": {
                        "login": "Hamoda96",
                        "name": "mahmoudhamouda",
                        "email": "personal@example.com",
                        "host": "github.com",
                    },
                    "madar": {
                        "login": "MHamoda25",
                        "name": "hamoda-work",
                        "email": "work@madarsoft.com",
                        "host": "github.com",
                    },
                },
                "provider_profiles": {
                    "claude": {
                        "personal": {"email": "personal@example.com"},
                        "shipblu": {
                            "dir": str(self.tmp / "claude-work"),
                            "email": "sb@shipblu.com",
                        },
                    }
                },
                "providers": {"claude": "personal"},
                "connections": {
                    "linear-personal": {
                        "transport": "http",
                        "url": "https://mcp.linear.app/mcp",
                        "about": "Linear personal (personal@example.com)",
                    },
                    "linear-shipblu": {
                        "transport": "http",
                        "url": "https://mcp.linear.app/mcp",
                        "about": "Linear ShipBlu (sb@shipblu.com)",
                    },
                    "github-hamoda96": {
                        "transport": "stdio",
                        "command": "/bin/echo",
                        "args": ["Hamoda96"],
                    },
                    "github-mhamoda25": {
                        "transport": "stdio",
                        "command": "/bin/echo",
                        "args": ["MHamoda25"],
                    },
                    "sentry": {
                        "transport": "http",
                        "url": "https://mcp.sentry.dev/mcp",
                        "about": "Sentry ShipBlu",
                    },
                    "zoho_sprints": {
                        "transport": "stdio",
                        "command": "/bin/echo",
                        "args": ["zoho"],
                    },
                    "figma-local": {
                        "transport": "stdio",
                        "command": "/bin/echo",
                        "args": ["figma"],
                    },
                },
            },
        )
        config.save_global(global_cfg)
        project_cfg = deep_merge(
            DEFAULT_PROJECT,
            {
                "project": {"platforms": ["android"]},
                "privacy": {"allowed_providers": ["claude", "codex", "agy"]},
                "tickets": {"tool": "linear", "server": "linear", "key": "SB"},
                "git": {"account": "personal"},
            },
        )
        config.save_project(project_cfg, self.paths)
        # Start with catalog `linear` + `github-hamoda96` managed in the project.
        linear_srv = mcp.lookup("linear", global_cfg)
        gh_srv = mcp.lookup("github-hamoda96", global_cfg)
        assert linear_srv is not None and gh_srv is not None
        changes = mcp.plan(self.root, [linear_srv, gh_srv], [], ["claude", "codex", "agy"])
        mcp.apply(self.root, changes)

    def _run_cli(self, argv: list[str]) -> tuple[int, str]:
        buf = io.StringIO()
        old = os.getcwd()
        os.chdir(self.root)
        try:
            with (
                redirect_stdout(buf),
                mock.patch("sys.stdin.isatty", return_value=False),
            ):
                code = cli.main(argv)
        finally:
            os.chdir(old)
        return code, buf.getvalue()

    def test_family_grouping_and_service_resolution(self) -> None:
        self.assertEqual(connect.family_of("linear-shipblu"), "linear")
        self.assertEqual(connect.family_of("github-hamoda96"), "github")
        self.assertEqual(connect.family_of("zoho_sprints"), "zoho")
        self.assertEqual(connect.family_of("figma-local"), "figma")
        self.assertEqual(connect.family_of("app-store-connect"), "app-store-connect")

        self.assertEqual(connect.resolve_service("claude", root=self.root), ("provider", "claude"))
        self.assertEqual(connect.resolve_service("github", root=self.root), ("github", "github"))
        self.assertEqual(
            connect.resolve_service("github-hamoda96", root=self.root), ("github", "github")
        )
        self.assertEqual(connect.resolve_service("linear", root=self.root), ("service", "linear"))
        self.assertEqual(
            connect.resolve_service("linear-shipblu", root=self.root), ("service", "linear")
        )
        self.assertEqual(connect.resolve_service("zoho", root=self.root), ("service", "zoho"))
        self.assertEqual(connect.resolve_service("figma", root=self.root), ("service", "figma"))
        self.assertEqual(connect.resolve_service("jira", root=self.root), ("service", "atlassian"))
        self.assertIsNone(connect.resolve_service("not-a-service", root=self.root))

    def test_overview_and_dynamic_service_status(self) -> None:
        code, out = self._run_cli(["connect"])
        self.assertEqual(code, 0)
        self.assertIn("AI agents", out)
        self.assertIn("claude: personal", out)
        self.assertIn("GitHub", out)
        self.assertIn("github-hamoda96", out)
        self.assertIn("linear:", out)
        self.assertIn("linear-shipblu", out)
        self.assertIn("sentry", out)

        code, out = self._run_cli(["linear"])
        self.assertEqual(code, 0)
        self.assertIn("linear-personal", out)
        self.assertIn("linear-shipblu", out)
        self.assertIn("tickets.server = linear", out)

        code, out = self._run_cli(["github"])
        self.assertEqual(code, 0)
        self.assertIn("Hamoda96", out)
        self.assertIn("MHamoda25", out)
        self.assertIn("github-hamoda96", out)

        with self.assertRaises(SystemExit) as ctx:
            self._run_cli(["definitely-unknown-cmd"])
        self.assertEqual(ctx.exception.code, 2)

    def test_direct_linear_switch_updates_mcp_and_tickets_then_off(self) -> None:
        code, out = self._run_cli(["linear", "shipblu"])
        self.assertEqual(code, 0, out)
        self.assertIn("now uses linear-shipblu", out)
        self.assertIn("Updated tickets.server = linear-shipblu", out)
        self.assertIn("codex mcp login linear-shipblu", out)

        for cli_name in ("claude", "codex", "agy"):
            srvs = mcp.servers_in(self.root, cli_name)
            self.assertIn("linear-shipblu", srvs)
            self.assertNotIn("linear", srvs)
        proj = config.load_project(self.paths)
        self.assertEqual(proj["tickets"]["server"], "linear-shipblu")

        # Turn Linear off completely
        code, out = self._run_cli(["linear", "off"])
        self.assertEqual(code, 0, out)
        self.assertIn("Turned off linear", out)
        for cli_name in ("claude", "codex", "agy"):
            self.assertNotIn("linear-shipblu", mcp.servers_in(self.root, cli_name))
        proj = config.load_project(self.paths)
        self.assertEqual(proj["tickets"]["server"], "")

    def test_single_variant_on_off_and_github_paired_switch(self) -> None:
        code, out = self._run_cli(["sentry", "on"])
        self.assertEqual(code, 0, out)
        self.assertIn("now uses sentry", out)
        self.assertIn("sentry", mcp.servers_in(self.root, "claude"))

        code, out = self._run_cli(["sentry", "off"])
        self.assertEqual(code, 0, out)
        self.assertNotIn("sentry", mcp.servers_in(self.root, "claude"))

        # Switching GitHub to `madar` updates git identity AND swaps MCP to github-mhamoda25
        code, out = self._run_cli(["github", "madar"])
        self.assertEqual(code, 0, out)
        self.assertIn("work@madarsoft.com", out)
        self.assertIn("now uses github-mhamoda25", out)
        self.assertEqual(accounts.effective_value(self.root, "user.email"), "work@madarsoft.com")
        self.assertIn("github-mhamoda25", mcp.servers_in(self.root, "claude"))
        self.assertNotIn("github-hamoda96", mcp.servers_in(self.root, "claude"))

        # With an open task, git commit identity stays unchanged while MCP can still switch
        h = flow.Harness.open(self.root)
        self.assertTrue(flow.start_task(h, "Demo", "Demo req", TaskType.FEATURE, Size.S).ok)
        code, out = self._run_cli(["github", "personal"])
        self.assertEqual(code, 0, out)
        self.assertIn("git commit identity was left unchanged", out)
        self.assertIn("now uses github-hamoda96", out)
        self.assertEqual(accounts.effective_value(self.root, "user.email"), "work@madarsoft.com")
        self.assertIn("github-hamoda96", mcp.servers_in(self.root, "claude"))

    def test_interactive_service_add_switch_remove_and_connect_hub(self) -> None:
        # 1. Interactive `manage_service("linear")`: add `linear-work`, enable, then remove it
        answers = iter(
            [
                "3",  # Add a new linear connection
                "work",  # label -> linear-work
                "",  # default URL https://mcp.linear.app/mcp
                "Linear Work (me@corp.com)",  # description
                "y",  # Use linear-work in this project now?
                "5",  # Remove a saved linear connection
                "3",  # pick linear-work (3rd saved)
                "y",  # confirm removal
                "5",  # Done (options: Switch, Add, Test, Remove, Done -> 5)
            ]
        )
        said: list[str] = []
        p = Prompter(ask=lambda _: next(answers), say=said.append)
        rc = connect.manage_service("linear", p, self.root)
        self.assertEqual(rc, 0)
        joined = "\n".join(said)
        self.assertIn("Saved linear-work", joined)
        self.assertIn("now uses linear-work", joined)
        self.assertIn("Removed linear-work", joined)
        self.assertNotIn("linear-work", config.load_global().get("connections", {}))

        # 2. Interactive `manage_connect`: enter linear -> switch to personal -> Back -> Done
        hub_labels = iter(
            [
                "Connection: linear",
                "Switch / enable linear for this project",
                "linear-personal (Linear personal (personal@example.com))",
                "Back",
                "Done",
            ]
        )
        hub_said: list[str] = []
        p2 = Prompter(ask=lambda _: next(hub_labels), say=hub_said.append)
        rc2 = connect.manage_connect(p2, self.root)
        self.assertEqual(rc2, 0)
        self.assertIn("linear-personal", mcp.servers_in(self.root, "claude"))

    def test_guard_policy_for_connect_and_dynamic_service_shortcuts(self) -> None:
        cfg = config.effective(config.load_global(), config.load_project(self.paths))
        lead = Policy(self.root, cfg, role="lead")
        sub = Policy(self.root, cfg, role="implementer")

        # Read-only status checks allowed for Lead
        self.assertEqual(lead.check_command("harness connect").verdict, Verdict.ALLOW)
        self.assertEqual(lead.check_command("harness connect linear").verdict, Verdict.ALLOW)
        self.assertEqual(lead.check_command("harness linear").verdict, Verdict.ALLOW)
        self.assertEqual(lead.check_command("harness github").verdict, Verdict.ALLOW)

        # Mutating switches require user approval
        self.assertEqual(lead.check_command("harness connect linear shipblu").verdict, Verdict.ASK)
        self.assertEqual(lead.check_command("harness linear shipblu").verdict, Verdict.ASK)
        self.assertEqual(lead.check_command("harness github madar").verdict, Verdict.ASK)
        self.assertEqual(lead.check_command("harness sentry off").verdict, Verdict.ASK)
        self.assertEqual(
            lead.check_command("harness connect claude shipblu --global").verdict, Verdict.ASK
        )

        # Subagents denied completely
        self.assertEqual(sub.check_command("harness connect").verdict, Verdict.DENY)
        self.assertEqual(sub.check_command("harness linear").verdict, Verdict.DENY)
