"""Managed blocks in agent files, guard hooks in each CLI, and the setup wizard."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

from mobile_harness import config
from mobile_harness.paths import ProjectPaths
from mobile_harness.rules import generator
from mobile_harness.setup.prompts import Prompter
from mobile_harness.setup.wizard import setup_global, setup_project

from .helpers import TempHomeTestCase, git, make_repo


class BlockTests(TempHomeTestCase):
    def test_upsert_keeps_the_users_text_and_remove_takes_only_ours(self) -> None:
        path = self.tmp / "AGENTS.md"
        path.write_text("# My rules\n\nBe kind.\n", encoding="utf-8")
        self.assertFalse(generator.upsert_block(path, "first"))
        self.assertFalse(generator.upsert_block(path, "second"))
        text = path.read_text(encoding="utf-8")
        self.assertIn("Be kind.", text)
        self.assertEqual(text.count(generator.BEGIN), 1)
        self.assertIn("second", text)
        self.assertNotIn("first", text)
        self.assertTrue(generator.remove_block(path, delete_if_empty=True))
        self.assertEqual(path.read_text(encoding="utf-8"), "# My rules\n\nBe kind.\n")

    def test_created_file_is_deleted_when_empty(self) -> None:
        path = self.tmp / "NEW.md"
        self.assertTrue(generator.upsert_block(path, "ours"))
        generator.remove_block(path, delete_if_empty=True)
        self.assertFalse(path.exists())

    def test_sync_and_remove_project(self) -> None:
        root = make_repo(self.tmp / "app")
        (root / "CLAUDE.md").write_text("# Team notes\n", encoding="utf-8")
        cfg = {"lead": {"name": "Hamoda", "language": "Egyptian Arabic"}}
        changes = generator.sync_project(root, cfg)
        self.assertEqual(len(changes), 2)
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("You are Hamoda, the Lead", agents)
        self.assertIn("Reply in Egyptian Arabic", agents)
        self.assertIn("@AGENTS.md", (root / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertEqual(git(root, "status", "--porcelain", "--", "AGENTS.md"), "")
        generator.sync_project(root, cfg)  # idempotent
        self.assertEqual((root / "AGENTS.md").read_text(encoding="utf-8"), agents)
        self.assertEqual(sorted(generator.remove_project(root)), ["AGENTS.md", "CLAUDE.md"])
        self.assertFalse((root / "AGENTS.md").exists(), "we created it, so it goes")
        self.assertEqual((root / "CLAUDE.md").read_text(encoding="utf-8"), "# Team notes\n")


class HookTests(TempHomeTestCase):
    def test_install_is_idempotent_and_keeps_other_hooks(self) -> None:
        home = self.tmp / "user"
        settings = home / ".claude" / "settings.json"
        settings.parent.mkdir(parents=True)
        mine = {"matcher": "Bash", "hooks": [{"type": "command", "command": "my-hook"}]}
        settings.write_text(json.dumps({"hooks": {"PreToolUse": [mine]}, "model": "x"}))
        generator.install_hook("claude", home)
        generator.install_hook("claude", home)
        data = json.loads(settings.read_text())
        self.assertEqual(len(data["hooks"]["PreToolUse"]), 2)
        self.assertEqual(data["hooks"]["PreToolUse"][0], mine)
        self.assertIn("mobile_harness guard claude", json.dumps(data["hooks"]))
        self.assertIn("Read(**/local.properties)", data["permissions"]["deny"])
        self.assertTrue(generator.hook_installed("claude", home))
        self.assertTrue(settings.with_name("settings.json.mobile-harness.bak").exists())
        self.assertTrue(generator.uninstall_hook("claude", home))
        data = json.loads(settings.read_text())
        self.assertEqual(data, {"hooks": {"PreToolUse": [mine]}, "model": "x"})
        self.assertFalse(generator.hook_installed("claude", home))

    def test_codex_and_agy_files(self) -> None:
        home = self.tmp / "user"
        for cli in ("codex", "agy"):
            path = generator.install_hook(cli, home)
            self.assertTrue(path.exists())
            self.assertTrue(generator.hook_installed(cli, home))
            self.assertNotIn("permissions", json.loads(path.read_text()))
            self.assertTrue(generator.uninstall_hook(cli, home))
            self.assertFalse(generator.hook_installed(cli, home))

    def test_agy_hooks_use_its_global_file_and_a_group_of_their_own(self) -> None:
        home = self.tmp / "user"
        path = home / ".gemini" / "config" / "hooks.json"
        self.assertEqual(generator.hook_files(home)["agy"], path)
        theirs = {"my-linter": {"PostToolUse": [{"matcher": "*", "hooks": []}]}}
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(theirs), encoding="utf-8")
        generator.install_hook("agy", home)
        generator.install_hook("agy", home)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(set(data), {"my-linter", generator.AGY_GROUP})
        group = data[generator.AGY_GROUP]
        self.assertTrue(group["enabled"])
        [entry] = group["PreToolUse"]
        self.assertEqual(entry["matcher"], "*")
        self.assertIn("mobile_harness guard agy", entry["hooks"][0]["command"])
        group["enabled"] = False
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertFalse(generator.hook_installed("agy", home), "a switched-off group is off")
        self.assertTrue(generator.uninstall_hook("agy", home))
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), theirs)
        self.assertFalse(generator.uninstall_hook("agy", home))

    def test_a_broken_settings_file_is_left_alone(self) -> None:
        home = self.tmp / "user"
        settings = home / ".claude" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text("{ not json")
        with self.assertRaises(ValueError):
            generator.install_hook("claude", home)
        self.assertEqual(settings.read_text(), "{ not json")


def scripted(answers: list[str]) -> tuple[Prompter, list[str]]:
    said: list[str] = []
    queue: Iterator[str] = iter(answers)
    return Prompter(ask=lambda _q: next(queue, ""), say=said.append), said


class WizardTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        home = str(self.tmp / "user")
        self._env = mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home})
        self._env.start()
        self._gh = mock.patch("mobile_harness.accounts.gh_logins", return_value=[])
        self._gh.start()
        self._found = mock.patch("mobile_harness.mcp.connections.discover", return_value=[])
        self._found.start()
        self._profiles = mock.patch("mobile_harness.providers.profiles.discover", return_value=[])
        self._profiles.start()

    def tearDown(self) -> None:
        self._profiles.stop()
        self._found.stop()
        self._gh.stop()
        self._env.stop()
        super().tearDown()

    def test_global_setup_with_answers(self) -> None:
        prompter, said = scripted(
            [
                "claude, codex",  # allowed CLIs
                "1",  # lead: claude
                "Hamoda",
                "Egyptian Arabic with English technical terms",
                "claude",  # planner
                "claude, codex",  # implementer
                "codex",  # qa
                "",  # we pick the models
                "",  # tester: default
                "n",  # commit
                "n",  # push
                "n",  # no GitHub accounts
                "",  # debug log on
                "y",  # guard in claude
                "n",  # guard in codex
            ]
        )
        cfg = setup_global(prompter)
        self.assertEqual(cfg["models"]["claude"]["planner"]["M"], "opus", "we picked")
        self.assertEqual(cfg["allowed_models"]["claude"], ["haiku", "sonnet", "opus"])
        self.assertEqual(cfg["privacy"]["allowed_providers"], ["claude", "codex"])
        self.assertEqual(cfg["lead"]["name"], "Hamoda")
        self.assertEqual(cfg["roles"]["qa"]["providers"], ["codex"])
        self.assertFalse(cfg["git"]["allow_commit"])
        saved = config.load_global()
        self.assertEqual(saved["lead"]["language"], "Egyptian Arabic with English technical terms")
        self.assertTrue(generator.hook_installed("claude", self.tmp / "user"))
        self.assertFalse(generator.hook_installed("codex", self.tmp / "user"))
        self.assertTrue(any("/hooks" in line for line in said), "Codex needs a one-time trust")

    def test_global_setup_where_the_user_picks_the_models(self) -> None:
        prompter, said = scripted(
            [
                "claude",  # allowed CLIs
                "",  # lead: claude
                "",  # name
                "",  # language
                "",  # planner
                "",  # implementer
                "",  # qa
                "2",  # I pick each model
                "2, 3",  # allowed: sonnet, opus
                "3",  # planner: opus
                "2",  # implementer: sonnet
                "1",  # qa: the CLI's default
                "",  # tester
                "n",  # commit
                "n",  # push
                "",  # no GitHub accounts (the default)
                "",  # debug log
                "n",  # guard in claude
            ]
        )
        cfg = setup_global(prompter)
        self.assertEqual(cfg["allowed_models"]["claude"], ["sonnet", "opus"])
        self.assertEqual(
            cfg["models"]["claude"]["planner"], {"S": "opus", "M": "opus", "L": "opus"}
        )
        self.assertEqual(cfg["models"]["claude"]["implementer"]["L"], "sonnet")
        self.assertEqual(cfg["models"]["claude"]["qa"]["M"], "")
        self.assertTrue(any("Allowed for the Lead to pick: sonnet, opus" in s for s in said))

    def test_project_setup_with_defaults(self) -> None:
        root = make_repo(self.tmp / "app")
        (root / "settings.gradle.kts").write_text('include(":app")\n', encoding="utf-8")
        (root / "app").mkdir()
        (root / "app/build.gradle.kts").write_text(
            'plugins { id("com.android.application") }\n', encoding="utf-8"
        )
        values = root / "app/src/main/res/values-ar"
        values.mkdir(parents=True)
        (values / "strings.xml").write_text("<resources/>\n", encoding="utf-8")
        prompter, said = scripted([])
        cfg = setup_project(prompter, root)
        self.assertEqual(cfg["project"]["platforms"], ["android"])
        self.assertEqual(cfg["locales"]["supported"], ["en", "ar"])
        paths = ProjectPaths(root)
        for path in (paths.config, paths.rules, paths.understanding, root / "AGENTS.md"):
            self.assertTrue(path.exists(), path)
        self.assertEqual(git(root, "status", "--porcelain", "--", ".mobile-harness"), "")
        self.assertTrue(any("doctor" in line for line in said))
        self.assertEqual(cfg["device"]["smoke_launch"], False, "off unless the user says yes")
        Path(paths.config).unlink()

    def test_project_setup_shows_the_gates_and_asks_about_the_device(self) -> None:
        root = make_repo(self.tmp / "app")
        (root / "settings.gradle.kts").write_text('include(":app")\n', encoding="utf-8")
        (root / "app").mkdir()
        (root / "app/build.gradle.kts").write_text(
            'plugins {\n    id("com.android.application")\n'
            '    id("org.jlleitschuh.gradle.ktlint")\n    id("io.github.takahirom.roborazzi")\n}\n',
            encoding="utf-8",
        )
        asked: list[str] = []
        said: list[str] = []

        def ask(question: str) -> str:
            asked.append(question)
            return "y" if "look for a crash" in question else ""

        cfg = setup_project(Prompter(ask=ask, say=said.append), root)
        self.assertTrue(cfg["device"]["smoke_launch"])
        self.assertFalse(cfg["device"]["crash_capture"])
        self.assertTrue(any("collect the app's crashes" in q for q in asked))
        self.assertEqual(
            cfg["checks"]["definition_of_done"],
            ["compile", "lint", "impacted_tests", "style", "screenshots", "detectors"],
        )
        self.assertTrue(any(line.startswith("Code style: ktlint.") for line in said))
        self.assertTrue(any(line.startswith("Screenshot tests: Roborazzi.") for line in said))

    def test_project_setup_finds_nested_android_strings_locales(self) -> None:
        root = make_repo(self.tmp / "nested_app")
        (root / "settings.gradle.kts").write_text(
            'include(":android-app", ":presentation-welcome")\n'
            'project(":android-app").projectDir = file("android/app")\n'
            'project(":presentation-welcome").projectDir = file("presentation/welcome")\n',
            encoding="utf-8",
        )
        (root / "android/app").mkdir(parents=True)
        (root / "android/app/build.gradle.kts").write_text(
            'plugins { id("com.android.application") }\n', encoding="utf-8"
        )
        values = root / "presentation/welcome/src/main/res/values-ar"
        values.mkdir(parents=True)
        (values / "strings.xml").write_text("<resources/>\n", encoding="utf-8")
        night = root / "presentation/welcome/src/main/res/values-night"
        night.mkdir(parents=True)
        (night / "strings.xml").write_text("<resources/>\n", encoding="utf-8")
        prompter, said = scripted([])
        cfg = setup_project(prompter, root)
        self.assertEqual(cfg["project"]["platforms"], ["android"])
        self.assertEqual(cfg["locales"]["supported"], ["en", "ar"])
        self.assertTrue(any("Translations found: ar." in line for line in said))

    def test_lead_rules_require_plain_chat_plan_without_raw_json(self) -> None:
        root = make_repo(self.tmp / "chat_rules")
        cfg = {"lead": {"name": "Lead", "language": "Egyptian Arabic"}}
        generator.sync_project(root, cfg)
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("Reply in Egyptian Arabic", agents)
        self.assertIn("Never paste", agents)
        self.assertIn("raw JSON", agents)
        self.assertNotIn("as printed", agents)

    def test_custom_profile_dir_hooks(self) -> None:
        custom = self.tmp / "claude-work"
        installed = generator.install_hook("claude", config_dir=custom)
        self.assertEqual(installed, custom / "settings.json")
        self.assertTrue(generator.hook_installed("claude", config_dir=custom))
        self.assertTrue(generator.uninstall_hook("claude", config_dir=custom))
        self.assertFalse(generator.hook_installed("claude", config_dir=custom))

    def test_global_and_project_setup_with_provider_profiles(self) -> None:
        from mobile_harness.providers import profiles as provider_profiles

        work_dir = self.tmp / "user" / ".claude-profiles" / "work"
        discovered = [
            provider_profiles.Discovered(
                "claude",
                "work",
                str(work_dir),
                provider_profiles.AuthStatus(
                    "claude", True, email="work@co.com", method="claude.ai"
                ),
            ),
            provider_profiles.Discovered(
                "agy",
                "default",
                "",
                provider_profiles.AuthStatus(
                    "agy", True, email="me@gmail.com", method="Google OAuth"
                ),
            ),
        ]
        prompter, said = scripted(
            [
                "claude, agy",  # allowed CLIs
                "1",  # lead: claude
                "Lead",
                "Egyptian Arabic",
                "claude",  # planner
                "agy",  # implementer
                "claude",  # qa
                "",  # recommended models
                "",  # tester
                "n",  # commit
                "n",  # push
                "n",  # no GitHub accounts
                "y",  # confirm & save detected accounts
                "y",  # keep claude work@co.com
                "work",  # short name for claude
                "y",  # keep agy me@gmail.com
                "personal",  # short name for agy
                "n",  # no additional profile
                "",  # debug log
                "y",  # guard in claude (installs in default + work_dir!)
                "n",  # guard in agy
            ]
        )
        with mock.patch.object(provider_profiles, "discover", return_value=discovered):
            global_cfg = setup_global(prompter)
        self.assertEqual(
            global_cfg["provider_profiles"]["claude"]["work"],
            {"dir": str(work_dir), "email": "work@co.com"},
        )
        self.assertEqual(
            global_cfg["provider_profiles"]["agy"]["personal"],
            {"email": "me@gmail.com"},
        )
        self.assertEqual(global_cfg["providers"]["claude"], "work")
        self.assertEqual(global_cfg["providers"]["agy"], "personal")
        self.assertTrue(generator.hook_installed("claude", config_dir=work_dir))

        # Project setup lets the user choose which global profile this project uses.
        root = make_repo(self.tmp / "app_profiles")
        (root / "settings.gradle.kts").write_text('include(":app")\n', encoding="utf-8")
        (root / "app").mkdir()
        (root / "app/build.gradle.kts").write_text(
            'plugins { id("com.android.application") }\n', encoding="utf-8"
        )
        with mock.patch.object(
            provider_profiles,
            "auth_status",
            return_value=provider_profiles.AuthStatus("claude", True, email="work@co.com"),
        ):
            proj_prompter, _ = scripted(
                [
                    "",  # architecture
                    "",  # build type
                    "",  # backend
                    "",  # lint
                    "",  # smoke launch
                    "",  # crash capture
                    "",  # allowed providers
                    "1",  # claude profile: work
                    "1",  # agy profile: personal
                ]
            )
            proj_cfg = setup_project(proj_prompter, root)
        self.assertEqual(proj_cfg["providers"], {"claude": "work", "agy": "personal"})
