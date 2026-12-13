"""The code map (Graphify), Claude's language server plugins and the caveman voice."""

from __future__ import annotations

import io
import json
import os
import shutil
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

from mobile_harness import cli, codemap, config, lsp, skills
from mobile_harness.config.schema import DEFAULT_GLOBAL, DEFAULT_PROJECT, deep_merge, validate
from mobile_harness.core import flow, snapshot
from mobile_harness.core.tasks import Size
from mobile_harness.guard.policy import MAP_ASK, Policy, Verdict
from mobile_harness.paths import ProjectPaths
from mobile_harness.proc import Result
from mobile_harness.providers.base import AgentCall
from mobile_harness.providers.claude import ClaudeProvider
from mobile_harness.rules import generator
from mobile_harness.skills import catalog
from mobile_harness.skills.lock import Installed

from .helpers import TempHomeTestCase, git, make_repo
from .test_flow import PLAN, QA_PASS, THEME, FlowTestCase, edit

EXE = "/opt/tools/graphify"
GRAPH = {"directed": True, "nodes": [{"id": "a"}, {"id": "b"}], "links": [{"s": "a", "t": "b"}]}


class FakeRun:
    """Records each command; a Graphify build or update writes graph.json like the real one."""

    def __init__(self, root: Path, code: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.root = root
        self.code, self.stdout, self.stderr = code, stdout, stderr
        self.calls: list[dict[str, Any]] = []

    def __call__(self, argv: list[str], **kw: Any) -> Result:
        self.calls.append({"argv": argv, **kw})
        if self.code == 0 and len(argv) > 1 and argv[1] in ("extract", "update"):
            out = Path(kw["env"]["GRAPHIFY_OUT"])
            out.mkdir(parents=True, exist_ok=True)
            (out / "graph.json").write_text(json.dumps(GRAPH), encoding="utf-8")
        return Result(argv, self.code, self.stdout, self.stderr, 1.0)


def which(present: dict[str, str]) -> Any:
    return lambda name: present.get(name)


class CodeMapTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")
        installed = mock.patch.object(codemap, "executable", return_value=EXE)
        installed.start()
        self.addCleanup(installed.stop)

    def test_build_reads_only_the_code_with_every_ai_backend_off(self) -> None:
        run = FakeRun(self.root)
        result = codemap.build(self.root, run)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.message, "built: 2 symbols, 1 links (1s)")
        call = run.calls[0]
        self.assertEqual(call["argv"], [EXE, "extract", str(self.root), "--code-only"])
        self.assertEqual(call["cwd"], self.root)
        self.assertEqual(
            call["env"],
            {
                "GRAPHIFY_OUT": str((self.root / ".mobile-harness" / "map").resolve()),
                "GRAPHIFY_BACKEND": "none",
                "GRAPHIFY_QUERY_LOG_DISABLE": "1",
            },
        )

    def test_update_builds_first_then_reads_only_the_changes(self) -> None:
        run = FakeRun(self.root)
        self.assertTrue(codemap.update(self.root, run).ok)
        self.assertEqual(run.calls[0]["argv"][1], "extract")
        self.assertTrue(codemap.update(self.root, run).ok)
        self.assertEqual(run.calls[1]["argv"], [EXE, "update", str(self.root), "--force"])

    def test_failures_say_why(self) -> None:
        failed = codemap.build(self.root, FakeRun(self.root, 1, stderr="boom\nno grammar"))
        self.assertFalse(failed.ok)
        self.assertEqual(failed.message, "Graphify failed: boom no grammar")

        def timed_out(argv: list[str], **kw: Any) -> Result:
            return Result(argv, -1, "", "", 900.0, timed_out=True)

        self.assertEqual(codemap.build(self.root, timed_out).message, "Graphify took too long")
        with mock.patch.object(codemap, "executable", return_value=None):
            self.assertIn("map install", codemap.update(self.root, FakeRun(self.root)).message)

    def test_refresh_runs_only_when_the_map_is_on(self) -> None:
        run, log = FakeRun(self.root), mock.Mock()
        self.assertFalse(codemap.refresh(self.root, {"map": {"enabled": False}}, log, run))
        self.assertEqual(run.calls, [])
        self.assertTrue(codemap.refresh(self.root, {"map": {"enabled": True}}, log, run))
        (kind,) = log.event.call_args.args
        self.assertEqual(kind, "map")
        self.assertTrue(log.event.call_args.kwargs["ok"])
        with mock.patch.object(codemap, "executable", return_value=None):
            self.assertFalse(codemap.refresh(self.root, {"map": {"enabled": True}}, log, run))

    def test_install_pins_the_reviewed_version(self) -> None:
        spec = f"graphifyy=={codemap.VERSION}"
        with mock.patch("shutil.which", which({"uv": "/bin/uv", "pipx": "/bin/pipx"})):
            self.assertEqual(
                codemap.install_argv(), ["/bin/uv", "tool", "install", "--force", spec]
            )
        with mock.patch("shutil.which", which({"pipx": "/bin/pipx"})):
            self.assertEqual(codemap.install_argv(), ["/bin/pipx", "install", "--force", spec])
        with mock.patch("shutil.which", which({})):
            self.assertIsNone(codemap.install_argv())
            ok, message = codemap.install(FakeRun(self.root))
        self.assertFalse(ok)
        self.assertIn("neither uv nor pipx", message)
        with mock.patch("shutil.which", which({"uv": "/bin/uv"})):
            ok, message = codemap.install(FakeRun(self.root, 1, stderr="no network"))
        self.assertFalse(ok)
        self.assertIn("no network", message)

    def test_status_lines(self) -> None:
        on, off = {"map": {"enabled": True}}, {"map": {"enabled": False}}
        reviewed = FakeRun(self.root, stdout=f"graphify {codemap.VERSION}\n")
        self.assertEqual(
            codemap.status(self.root, off, reviewed),
            [(None, f"off (Graphify {codemap.VERSION} is installed)", "mobile-harness map on")],
        )
        self.assertEqual(
            codemap.status(self.root, on, reviewed),
            [(False, "on, but it is not built yet", "mobile-harness map update")],
        )
        codemap.build(self.root, FakeRun(self.root))
        ((ok, detail, _),) = codemap.status(self.root, on, reviewed)
        self.assertTrue(ok)
        self.assertEqual(detail, "on: 2 symbols, 1 links, updated just now (Graphify)")
        other = codemap.status(self.root, on, FakeRun(self.root, stdout="graphify 0.9.130\n"))
        self.assertIn("the reviewed version is", other[0][1])
        with mock.patch.object(codemap, "executable", return_value=None):
            self.assertEqual(
                codemap.status(self.root, on, reviewed),
                [(False, "on, but Graphify is not installed", "mobile-harness map install")],
            )

    def test_lookups_check_their_words_and_name_this_command(self) -> None:
        self.assertEqual(codemap.lookup_problem("def", []), "usage: mobile-harness map def <Name>")
        self.assertEqual(
            codemap.lookup_problem("chain", ["a"]), "usage: mobile-harness map chain <from> <to>"
        )
        self.assertEqual(codemap.lookup_problem("install", ["x"]), "unknown lookup: install")
        self.assertIsNone(codemap.lookup_problem("query", ["where is the token saved"]))
        self.assertEqual(
            codemap.lookup_problem("query", ["--out=/tmp/x"]), "a name cannot start with '-'"
        )
        hint = "not found: no symbol matching 'X'\n  try `graphify def X`, or `graphify outline`\n"
        run = FakeRun(self.root, 4, stdout=hint)
        out = codemap.lookup(self.root, "def", ["X"], depth=3, budget=500, runner=run)
        self.assertEqual(run.calls[0]["argv"], [EXE, "def", "X"], "def takes no depth or budget")
        self.assertIn("`mobile-harness map def X`", out.stdout)
        self.assertNotIn("`graphify", out.stdout)
        self.assertEqual(out.returncode, 4)
        codemap.lookup(self.root, "query", ["login"], depth=3, budget=500, runner=run)
        self.assertEqual(
            run.calls[1]["argv"], [EXE, "query", "login", "--depth", "3", "--budget", "500"]
        )

    def test_notes_for_the_team_and_the_lead(self) -> None:
        self.assertEqual(codemap.role_note(self.root, "planner"), "", "no map yet")
        codemap.build(self.root, FakeRun(self.root))
        note = codemap.role_note(self.root, "qa")
        self.assertIn("## Code map", note)
        self.assertIn("`mobile-harness map def <Name>`", note)
        self.assertIn(codemap.ROLE_TIP["qa"], note)
        self.assertNotIn("may miss recent changes", note)
        self.assertIn("may miss recent changes", codemap.role_note(self.root, "qa", fresh=False))
        self.assertEqual(codemap.role_note(self.root, "tester"), "")
        self.assertEqual(codemap.rules_note(self.root, {"map": {"enabled": False}}), "")
        self.assertIn(
            "mobile-harness map query", codemap.rules_note(self.root, {"map": {"enabled": True}})
        )

    def test_setting_is_checked(self) -> None:
        cfg = deep_merge(deep_merge(DEFAULT_GLOBAL, DEFAULT_PROJECT), {"map": {"enabled": "yes"}})
        self.assertIn("map.enabled must be true or false", validate(cfg))
        cfg["map"]["enabled"] = True
        self.assertEqual(validate(cfg), [])


class GuardTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")

    def verdict(self, command: str, role: str = "lead") -> Verdict:
        return Policy(self.root, {}, role=role).check_command(command).verdict

    def test_team_agents_may_only_look_things_up(self) -> None:
        for role in ("planner", "implementer", "qa"):
            for command in (
                "mobile-harness map def LoginViewModel",
                "mobile-harness map callers signIn --depth 2",
                'mobile-harness map query "where is the token saved" --budget 800',
                "mobile-harness map",
                "mobile-harness map show",
                "mh map outline app/src/main/Login.kt",
            ):
                self.assertEqual(self.verdict(command, role), Verdict.ALLOW, (role, command))
            for command in ("mobile-harness map update", "mobile-harness map on", "mh task status"):
                self.assertEqual(self.verdict(command, role), Verdict.DENY, (role, command))

    def test_the_lead_asks_before_changing_settings_or_installing(self) -> None:
        for action in MAP_ASK:
            decision = Policy(self.root, {}).check_command(f"mobile-harness map {action}")
            self.assertEqual(decision.verdict, Verdict.ASK, action)
            self.assertEqual(decision.reason, MAP_ASK[action])
        self.assertEqual(self.verdict("mobile-harness map update"), Verdict.ALLOW)
        self.assertEqual(self.verdict("mobile-harness lsp add kotlin-lsp"), Verdict.ASK)
        self.assertEqual(self.verdict("mobile-harness lsp remove swift-lsp"), Verdict.ASK)
        self.assertEqual(self.verdict("mobile-harness lsp"), Verdict.ALLOW)

    def test_graphify_itself(self) -> None:
        for command in ("graphify def Foo", "graphify callers Foo", "graphify --version"):
            self.assertEqual(self.verdict(command, "qa"), Verdict.ALLOW, command)
        for command in (
            "graphify install --project",
            "graphify extract .",
            "graphify claude install",
            "graphify add https://example.com/paper",
            "graphify hook install",
        ):
            self.assertEqual(self.verdict(command), Verdict.ASK, command)

    def test_installing_software_asks(self) -> None:
        for command in (
            "pipx install graphifyy",
            "brew install JetBrains/utils/kotlin-lsp",
            "uv tool install graphifyy",
        ):
            self.assertEqual(self.verdict(command), Verdict.ASK, command)
        self.assertEqual(self.verdict("brew list"), Verdict.ALLOW)

    def test_claude_team_agents_may_run_lookups(self) -> None:
        call = AgentCall(role="qa", prompt="x", cwd=self.root, work_dir=self.tmp)
        argv, _ = ClaudeProvider().command(call, "claude")
        allowed = next(a for a in argv if a.startswith("--allowedTools="))
        self.assertIn("Bash(mobile-harness map *)", allowed)


class CliTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")
        git(self.root, "commit", "-q", "--allow-empty", "-m", "init")
        self.paths = ProjectPaths(self.root).ensure()
        config.save_project(deep_merge(DEFAULT_PROJECT, {}), self.paths)
        self.old = Path.cwd()
        os.chdir(self.root)

    def tearDown(self) -> None:
        os.chdir(self.old)
        super().tearDown()

    def run_cli(self, *args: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue() + err.getvalue()

    def saved(self) -> dict[str, Any]:
        return config.load_project(self.paths)

    def test_show_and_lookups_without_a_map(self) -> None:
        with mock.patch.object(codemap, "executable", return_value=None):
            code, text = self.run_cli("map")
            self.assertEqual(code, 0)
            self.assertIn("off (Graphify is not installed)", text)
            code, text = self.run_cli("map", "def", "LoginViewModel")
        self.assertEqual(code, 1)
        self.assertIn("This project has no code map", text)
        code, text = self.run_cli("map", "chain", "a")
        self.assertEqual(code, 1)
        self.assertIn("usage: mobile-harness map chain <from> <to>", text)

    def test_on_lookup_and_off(self) -> None:
        generator.sync_project(self.root, config.effective(config.load_global(), self.saved()))
        with (
            mock.patch.object(codemap, "executable", return_value=EXE),
            mock.patch.object(codemap, "proc") as proc,
        ):
            proc.run.side_effect = FakeRun(self.root, stdout=f"graphify {codemap.VERSION}\n")
            code, text = self.run_cli("map", "on")
            self.assertEqual(code, 0, text)
            self.assertIn("Code map built: 2 symbols, 1 links", text)
            self.assertIn("AGENTS.md: the Lead's instructions are updated.", text)
            self.assertTrue(self.saved()["map"]["enabled"])
            self.assertIn("Code map:", (self.root / "AGENTS.md").read_text(encoding="utf-8"))
            proc.run.side_effect = FakeRun(self.root, stdout="LoginViewModel.kt:3  class X\n")
            code, text = self.run_cli("map", "def", "LoginViewModel")
            self.assertEqual((code, text), (0, "LoginViewModel.kt:3  class X\n"))
            proc.run.side_effect = FakeRun(self.root, 4, stdout="not found\n")
            code, _ = self.run_cli("map", "def", "Nope")
            self.assertEqual(code, 4, "Graphify's exit code passes through")
        code, text = self.run_cli("map", "off")
        self.assertEqual(code, 0, text)
        self.assertFalse(self.saved()["map"]["enabled"])
        self.assertFalse(codemap.folder(self.root).exists())
        self.assertNotIn("Code map:", (self.root / "AGENTS.md").read_text(encoding="utf-8"))

    def test_on_installs_graphify_when_it_is_missing(self) -> None:
        with (
            mock.patch.object(codemap, "executable", return_value=None),
            mock.patch.object(codemap, "install", return_value=(False, "no uv")) as install,
        ):
            code, text = self.run_cli("map", "on")
        self.assertEqual(code, 1)
        install.assert_called_once()
        self.assertIn("✗ no uv", text)
        self.assertFalse(self.saved().get("map", {}).get("enabled"))


class TeamUsesTheMapTests(FlowTestCase):
    project_cfg = {"map": {"enabled": True}}

    def test_each_turn_refreshes_the_map_and_gets_its_note(self) -> None:
        updates: list[Path] = []

        def update(root: Path, runner: Any = None) -> codemap.Built:
            updates.append(root)
            codemap.folder(root).mkdir(parents=True, exist_ok=True)
            codemap.graph_file(root).write_text(json.dumps(GRAPH), encoding="utf-8")
            return codemap.Built(True, "updated")

        with (
            mock.patch.object(codemap, "executable", return_value=EXE),
            mock.patch.object(codemap, "update", side_effect=update),
        ):
            self.start(Size.M)
            self.team.planner.append(PLAN)
            flow.run_pipeline(self.harness())
            self.assertTrue(flow.approve_plan(self.harness()).ok)
            self.team.implementer.append(edit((THEME, "val dark = true\n")))
            self.team.qa.append(QA_PASS)
            result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(updates), 3, "before the planner, the implementer and QA")
        for role in ("planner", "implementer", "qa"):
            prompt = self.team.prompts[role][0]
            self.assertIn("## Code map", prompt, role)
            self.assertIn(codemap.ROLE_TIP[role], prompt, role)
        self.assertFalse(
            any(
                ".mobile-harness" in path
                for path in self.harness().store.require_active().agent_files
            )
        )

    def test_no_note_when_graphify_is_missing(self) -> None:
        with mock.patch.object(codemap, "executable", return_value=None):
            self.start()
            self.team.implementer.append(edit(("README.md", "# My app\n")))
            flow.run_pipeline(self.harness())
        self.assertNotIn("## Code map", self.team.prompts["implementer"][0])


@unittest.skipUnless(shutil.which("graphify"), "Graphify is not installed")
class RealGraphifyTests(TempHomeTestCase):
    """With the real Graphify: a tiny Kotlin project, built and looked up offline."""

    def test_build_and_look_up(self) -> None:
        root = make_repo(self.tmp / "app")
        source = root / "app/src/main/java/com/example/LoginViewModel.kt"
        source.parent.mkdir(parents=True)
        source.write_text(
            "package com.example\n\n"
            "class LoginViewModel(private val repo: AuthRepository) {\n"
            "    fun login(user: String): Boolean = repo.signIn(user)\n}\n\n"
            "class AuthRepository {\n"
            "    fun signIn(user: String): Boolean = user.isNotBlank()\n}\n",
            encoding="utf-8",
        )
        snapshot.ensure_excluded(root)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "init")
        built = codemap.build(root)
        self.assertTrue(built.ok, built.message)
        found = codemap.lookup(root, "def", ["LoginViewModel"])
        self.assertEqual(found.returncode, 0, found.stdout + found.stderr)
        self.assertIn("LoginViewModel.kt:3", found.stdout)
        callers = codemap.lookup(root, "callers", ["signIn"])
        self.assertIn("LoginViewModel.kt:4", callers.stdout)
        self.assertEqual(codemap.lookup(root, "def", ["Nope"]).returncode, 4)
        self.assertEqual(git(root, "status", "--porcelain"), "", "nothing written outside the map")
        self.assertTrue(codemap.update(root).ok)


class LspTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")
        found = mock.patch.object(lsp, "claude", return_value="/bin/claude")
        found.start()
        self.addCleanup(found.stop)

    def listing(self, *entries: dict[str, Any]) -> FakeRun:
        return FakeRun(self.root, stdout=json.dumps(list(entries)))

    def test_plugins_per_platform(self) -> None:
        names = lambda platforms: [p.name for p in lsp.for_platforms(platforms)]  # noqa: E731
        self.assertEqual(names(["android"]), ["kotlin-lsp"])
        self.assertEqual(names(["ios"]), ["swift-lsp"])
        self.assertEqual(names(["kmp"]), ["swift-lsp", "kotlin-lsp"])
        self.assertEqual(names(["react-native"]), ["typescript-lsp"])
        self.assertEqual(names(["flutter"]), [])

    def test_installed_reads_this_projects_plugins(self) -> None:
        other = str(self.tmp / "other")
        run = self.listing(
            {"id": "kotlin-lsp@claude-plugins-official", "scope": "local",
             "projectPath": str(self.root), "enabled": True},
            {"id": "swift-lsp@claude-plugins-official", "scope": "local",
             "projectPath": other, "enabled": True},
            {"id": "typescript-lsp@claude-plugins-official", "scope": "user", "enabled": True},
            {"id": "gopls-lsp@claude-plugins-official", "scope": "user", "enabled": True},
            {"id": "kotlin-lsp@someone-else", "scope": "user", "enabled": True},
        )  # fmt: skip
        found = lsp.installed(self.root, run)
        self.assertEqual(sorted(found or {}), ["kotlin-lsp", "typescript-lsp"])
        self.assertEqual(run.calls[0]["argv"], ["/bin/claude", "plugin", "list", "--json"])
        self.assertIsNone(lsp.installed(self.root, FakeRun(self.root, stdout="not json")))
        with mock.patch.object(lsp, "claude", return_value=None):
            self.assertIsNone(lsp.installed(self.root, run))

    def test_add_installs_for_this_project_only(self) -> None:
        ok_line = '{"command":"install","outcome":"ok","message":"Successfully installed"}'
        run = FakeRun(self.root, stdout=f"some text\n{ok_line}\n")
        result = lsp.add(self.root, [lsp.BY_NAME["swift-lsp"]], run)
        self.assertEqual(result, {"swift-lsp": (True, "Successfully installed")})
        self.assertEqual(
            run.calls[0]["argv"],
            ["/bin/claude", "plugin", "install", "swift-lsp@claude-plugins-official",
             "--scope", "local", "--json"],
        )  # fmt: skip
        self.assertEqual(run.calls[0]["cwd"], self.root)
        failed = '{"command":"install","outcome":"failed","message":"Plugin not found"}'
        result = lsp.add(self.root, [lsp.BY_NAME["swift-lsp"]], FakeRun(self.root, 1, failed))
        self.assertEqual(result["swift-lsp"], (False, "Plugin not found"))
        exclude = (self.root / ".git/info/exclude").read_text(encoding="utf-8")
        self.assertIn("/.claude/settings.local.json", exclude.splitlines())

    def test_add_registers_the_official_marketplace_when_it_is_missing(self) -> None:
        missing = (
            '{"command":"install","outcome":"failed",'
            '"message":"Marketplace \\"claude-plugins-official\\" not found"}'
        )
        done = '{"command":"install","outcome":"ok","message":"Successfully installed"}'
        answers = [missing, "", done]
        calls: list[list[str]] = []

        def run(argv: list[str], **kw: Any) -> Result:
            calls.append(argv)
            return Result(argv, 0, answers.pop(0), "", 1.0)

        result = lsp.add(self.root, [lsp.BY_NAME["kotlin-lsp"]], run)
        self.assertEqual(result, {"kotlin-lsp": (True, "Successfully installed")})
        self.assertEqual(
            calls[1],
            ["/bin/claude", "plugin", "marketplace", "add", "anthropics/claude-plugins-official"],
        )
        self.assertEqual(
            calls[2][:4], ["/bin/claude", "plugin", "install", "kotlin-lsp@claude-plugins-official"]
        )

    def test_status(self) -> None:
        here = {"scope": "local", "projectPath": str(self.root), "enabled": True}
        run = self.listing({"id": "kotlin-lsp@claude-plugins-official", **here})
        servers = which({"kotlin-lsp": "/bin/kotlin-lsp"})
        self.assertEqual(lsp.status(self.root, ["android"], ["codex"], run), [])
        with mock.patch("shutil.which", servers):
            ((ok, detail, _),) = lsp.status(self.root, ["android"], ["claude"], run)
        self.assertTrue(ok)
        self.assertIn("Claude sees Kotlin errors right after each edit", detail)
        with mock.patch("shutil.which", which({})):
            ((ok, detail, fix),) = lsp.status(self.root, ["android"], ["claude"], run)
        self.assertIsNone(ok)
        self.assertIn("its server `kotlin-lsp` is not installed", detail)
        self.assertEqual(fix, "brew install JetBrains/utils/kotlin-lsp")
        nothing = self.listing()
        self.assertEqual(lsp.status(self.root, ["android"], ["claude"], nothing), [])
        ((_, detail, fix),) = lsp.status(self.root, ["android"], ["claude"], nothing, every=True)
        self.assertIn("Alpha", detail)
        self.assertEqual(fix, "mobile-harness lsp add kotlin-lsp")
        ((_, detail, _),) = lsp.status(self.root, ["ios"], ["claude"], nothing)
        self.assertIn("swift-lsp is not installed", detail)


class CavemanTests(TempHomeTestCase):
    def test_catalog_entry(self) -> None:
        skill = catalog.BY_NAME["caveman"]
        self.assertEqual(skill.source.repo, "JuliusBrussee/caveman")
        self.assertEqual(skill.source.commit, "35c0b3066f039a5e49f07faec2585270da15e37f")
        self.assertEqual(skill.roles, ("lead",))
        self.assertEqual(skill.tier, "core")
        self.assertEqual(skill.platforms, catalog.EVERY_PLATFORM)
        self.assertIn("does not install them", skill.notes)

    def test_only_the_lead_gets_the_voice(self) -> None:
        root = make_repo(self.tmp / "app")
        (root / ".agents/skills/caveman").mkdir(parents=True)
        skill = catalog.BY_NAME["caveman"]
        entry = {
            "source": skill.source.repo,
            "commit": skill.source.commit,
            "computedHash": skill.hash,
        }
        with mock.patch.object(
            skills, "installed", return_value=[Installed("caveman", "ok", entry, skill)]
        ):
            self.assertIn(skills.VOICE, skills.rules_note(root))
            for role in ("planner", "implementer", "qa"):
                self.assertEqual(skills.role_note(root, role), "", role)
        changed = Installed("caveman", "modified", entry, skill)
        with mock.patch.object(skills, "installed", return_value=[changed]):
            self.assertNotIn(skills.VOICE, skills.rules_note(root))
