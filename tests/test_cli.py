"""The command line, run in-process."""

from __future__ import annotations

import io
import json
import os
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from mobile_harness import cli, config
from mobile_harness.config.schema import DEFAULT_PROJECT, deep_merge
from mobile_harness.paths import ProjectPaths

from .helpers import TempHomeTestCase, git, make_repo


class CliTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")
        (self.root / "README.md").write_text("# App\n", encoding="utf-8")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "init")
        self._old_cwd = os.getcwd()
        os.chdir(self.root)

    def tearDown(self) -> None:
        os.chdir(self._old_cwd)
        super().tearDown()

    def set_up_project(self) -> ProjectPaths:
        paths = ProjectPaths(self.root).ensure()
        config.save_project(deep_merge(DEFAULT_PROJECT, {}), paths)
        return paths

    def run_cli(self, *argv: str, stdin: str = "") -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch("sys.stdin", io.StringIO(stdin)),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            try:
                code = cli.main(list(argv))
            except SystemExit as exc:  # argparse exits for --version and usage errors
                code = int(exc.code or 0)
        return code, out.getvalue(), err.getvalue()

    def test_version_and_help(self) -> None:
        code, out, _ = self.run_cli("--version")
        self.assertEqual(code, 0)
        self.assertIn("mobile-harness", out)
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn("task", out)

    def test_task_commands_need_setup(self) -> None:
        code, out, _ = self.run_cli("task", "status")
        self.assertEqual(code, 1)
        self.assertIn("mobile-harness setup project", out)

    def test_task_lifecycle_without_agents(self) -> None:
        paths = self.set_up_project()
        code, out, _ = self.run_cli(
            "task", "new", "Fix typo", "--size", "S", "--request", "-", stdin="Fix the README typo"
        )
        self.assertEqual(code, 0, out)
        self.assertIn("Started task 001-fix-typo", out)
        self.assertIn("task run --background", self.run_cli("task", "status")[1])
        self.assertEqual(self.run_cli("task", "show", "request")[1].strip(), "Fix the README typo")
        code, out, _ = self.run_cli("task", "new", "Another")
        self.assertEqual(code, 1)
        self.assertIn("still created", out)
        code, out, _ = self.run_cli("task", "approve")
        self.assertEqual(code, 1)
        self.assertEqual(self.run_cli("task", "cancel")[0], 0)
        self.assertIn("001-fix-typo", self.run_cli("task", "history")[1])
        self.assertTrue(paths.history.exists())
        code, out, _ = self.run_cli("task", "status", "--json")
        self.assertEqual(json.loads(out)["message"], "No active task.")

    def test_models_and_a_task_model(self) -> None:
        self.set_up_project()
        code, out, _ = self.run_cli(
            "config", "set", "allowed_models.claude", '["sonnet", "opus"]', "--scope", "project"
        )
        self.assertEqual(code, 0, out)
        code, out, _ = self.run_cli("models")
        self.assertEqual(code, 0, out)
        self.assertIn("Allowed for the Lead to pick: sonnet, opus", out)
        self.assertIn("Offered: the aliases haiku, sonnet, opus, fable", out)
        self.assertIn("config set allowed_models.<provider>", out)
        self.run_cli("task", "new", "Fix typo", "--size", "S")
        code, out, _ = self.run_cli("task", "model", "implementer", "opus", "--reason", "hard")
        self.assertEqual(code, 0, out)
        self.assertIn("claude opus", out)
        code, out, _ = self.run_cli("task", "model", "qa", "haiku", "--reason", "fast")
        self.assertEqual(code, 1)
        self.assertIn("--user-choice", out)
        code, out, _ = self.run_cli("task", "include-edits")
        self.assertEqual(code, 1)
        self.assertIn("stops before the next step", out)

    def test_approve_needs_a_person(self) -> None:
        self.set_up_project()
        code, out, _ = self.run_cli("approve")
        self.assertEqual(code, 1)
        self.assertIn("own terminal", out)

    def test_setup_needs_a_terminal(self) -> None:
        code, out, _ = self.run_cli("setup", "project")
        self.assertEqual(code, 1)
        self.assertIn("own terminal", out)

    def test_guard_entry_point(self) -> None:
        self.set_up_project()
        event = {
            "cwd": str(self.root),
            "tool_name": "Read",
            "tool_input": {"file_path": "local.properties"},
        }
        code, out, _ = self.run_cli("guard", "claude", stdin=json.dumps(event))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_config_set_get_and_validation(self) -> None:
        self.set_up_project()
        code, out, _ = self.run_cli("config", "set", "budget.S", "1234", "--scope", "project")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.run_cli("config", "get", "budget.S")[1].strip(), "1234")
        code, out, _ = self.run_cli("config", "set", "budget.S", "-5", "--scope", "project")
        self.assertEqual(code, 1)
        self.assertIn("Not saved", out)
        code, out, _ = self.run_cli("config", "get", "nothing.here")
        self.assertEqual(code, 1)
        code, out, _ = self.run_cli("config", "set", "git.allow_push", "true")
        self.assertEqual(code, 0, out)
        self.assertTrue(config.load_global()["git"]["allow_push"])
        self.assertIn("[git]", self.run_cli("config", "show", "--scope", "global")[1])

    def test_rules_add(self) -> None:
        paths = self.set_up_project()
        code, out, _ = self.run_cli("rules", "add", "Use Hilt for dependency injection.")
        self.assertEqual(code, 0, out)
        self.assertIn("- Use Hilt for dependency injection.", paths.rules.read_text())
        self.assertIn(
            "already saved", self.run_cli("rules", "add", "Use Hilt for  dependency injection.")[1]
        )

    def test_detect_check_and_debug_report(self) -> None:
        self.set_up_project()
        code, out, _ = self.run_cli("detect")
        self.assertEqual(code, 1)
        self.assertIn("No mobile platform", out)
        (self.root / "notes.txt").write_text("hello\n", encoding="utf-8")
        code, out, _ = self.run_cli("check", "--detectors-only")
        self.assertEqual(code, 0, out)
        self.assertIn("1 changed file(s)", out)
        code, out, _ = self.run_cli("debug", "report")
        self.assertEqual(code, 0, out)
        [report] = list((self.root / ".mobile-harness").glob("debug-report-*.zip"))
        with zipfile.ZipFile(report) as bundle:
            self.assertIn("summary.json", bundle.namelist())

    def test_unexpected_errors_are_short(self) -> None:
        self.set_up_project()
        with mock.patch("mobile_harness.core.flow.status", side_effect=RuntimeError("kaboom")):
            code, out, _ = self.run_cli("task", "status")
        self.assertEqual(code, 1)
        self.assertIn("kaboom", out)
        self.assertIn("debug report", out)
        self.assertNotIn("Traceback", out)
        log = "".join(p.read_text() for p in (self.root / ".mobile-harness/debug").glob("*.jsonl"))
        self.assertIn("kaboom", log)


class ScanDoctorTests(TempHomeTestCase):
    def test_scan_and_doctor_on_a_small_android_project(self) -> None:
        from mobile_harness import doctor
        from mobile_harness.scan import scan

        root = make_repo(self.tmp / "app")
        (root / "settings.gradle.kts").write_text('include(":app")\n', encoding="utf-8")
        (root / "app").mkdir()
        (root / "app/build.gradle.kts").write_text(
            'plugins { id("com.android.application") }\n', encoding="utf-8"
        )
        source = root / "app/src/main/java/com/x/HomeViewModel.kt"
        source.parent.mkdir(parents=True)
        source.write_text("class HomeViewModel : ViewModel()\n", encoding="utf-8")
        text = scan(root)
        self.assertIn("android", text.lower())
        self.assertTrue((root / ".mobile-harness/understanding.md").exists())
        lines = doctor.project_checks(root)
        self.assertTrue(lines)
        self.assertTrue(all(line.render() for line in lines))
        names = " ".join(line.name for line in lines)
        self.assertIn("setup", names.lower())


class PathHelpersTests(TempHomeTestCase):
    def test_text_arg(self) -> None:
        with mock.patch("sys.stdin", io.StringIO("from stdin")):
            self.assertEqual(cli._text_arg("-"), "from stdin")
        self.assertEqual(cli._text_arg("plain"), "plain")
        self.assertIsInstance(Path(self.tmp), Path)
