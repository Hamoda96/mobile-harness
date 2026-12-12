"""Working next to other agent setups, mainly the older android-agent-harness kit."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

from mobile_harness import coexist, config, doctor
from mobile_harness.cli import main
from mobile_harness.config.schema import DEFAULT_GLOBAL, DEFAULT_PROJECT, deep_merge
from mobile_harness.core import snapshot
from mobile_harness.paths import ProjectPaths
from mobile_harness.rules import generator
from mobile_harness.setup.prompts import Prompter
from mobile_harness.setup.wizard import setup_project

from .helpers import TempHomeTestCase, git, make_repo

KIT_HOOKS = {
    "adb-and-git-safety": {
        "enabled": True,
        "PreToolUse": [
            {
                "matcher": "run_command|write_file",
                "hooks": [{"type": "command", "command": "python scripts/pre_tool_safety.py"}],
            }
        ],
    },
    "turn-start-reminder": {
        "enabled": True,
        "PreInvocation": [{"type": "command", "command": "python scripts/reminder.py"}],
    },
    "team-linter": {"enabled": False, "PostToolUse": []},
}


def make_kit(root: Path, *, whole_file_agents: bool = True) -> Path:
    agents = root / ".agents"
    (agents / "scripts").mkdir(parents=True)
    (agents / "VERSION").write_text("1.5.24\n", encoding="utf-8")
    (agents / "harness.py").write_text("# the kit\n", encoding="utf-8")
    (agents / "scripts" / "workflow.py").write_text("# the kit\n", encoding="utf-8")
    (agents / "hooks.json").write_text(json.dumps(KIT_HOOKS, indent=2), encoding="utf-8")
    if whole_file_agents:
        agents_md = "<!-- managed-by: android-agent-harness -->\n# Kit rules\nUse workflow.py.\n"
    else:
        agents_md = (
            "# My rules\n\n<!-- BEGIN ANDROID-HARNESS MANAGED BLOCK -->\n"
            "<!-- managed-by: android-agent-harness -->\nKit rules\n"
            "<!-- END ANDROID-HARNESS MANAGED BLOCK -->\n"
        )
    (root / "AGENTS.md").write_text(agents_md, encoding="utf-8")
    (root / "GEMINI.md").write_text(
        "<!-- BEGIN ANDROID-HARNESS MANAGED BLOCK -->\n<!-- managed-by: android-agent-harness -->"
        "\nKit rules\n<!-- END ANDROID-HARNESS MANAGED BLOCK -->\n",
        encoding="utf-8",
    )
    return root


def commit_all(root: Path) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "app with the kit")


def scripted(answers: list[str]) -> tuple[Prompter, list[str]]:
    said: list[str] = []
    queue: Iterator[str] = iter(answers)
    return Prompter(ask=lambda _q: next(queue, ""), say=said.append), said


def hook_groups(root: Path) -> dict[str, bool]:
    data = json.loads((root / ".agents" / "hooks.json").read_text(encoding="utf-8"))
    return {name: group.get("enabled", True) for name, group in data.items()}


class DetectTests(TempHomeTestCase):
    def test_the_kit_its_hooks_and_the_files_it_rewrites(self) -> None:
        root = make_kit(make_repo(self.tmp / "app"))
        found = coexist.detect(root)
        assert found.kit is not None
        self.assertEqual(found.kit.version, "1.5.24")
        self.assertEqual(found.kit.hooks_on, ["adb-and-git-safety", "turn-start-reminder"])
        self.assertEqual(found.kit.rewrites, ["AGENTS.md"], "GEMINI.md has a block: merged safely")
        self.assertTrue(found.blocks_agy())
        text = "\n".join(coexist.describe(found))
        self.assertIn("1.5.24", text)
        self.assertIn("rules sync", text)

    def test_a_kit_block_inside_your_own_file_is_not_rewritten(self) -> None:
        root = make_kit(make_repo(self.tmp / "app"), whole_file_agents=False)
        found = coexist.detect(root)
        assert found.kit is not None
        self.assertEqual(found.kit.rewrites, [])

    def test_an_agents_folder_alone_is_not_the_kit(self) -> None:
        root = make_repo(self.tmp / "app")
        (root / ".agents" / "skills").mkdir(parents=True)
        (root / ".agents" / "hooks.json").write_text("{}", encoding="utf-8")
        found = coexist.detect(root)
        self.assertIsNone(found.kit)
        self.assertFalse(found.blocks_agy())
        self.assertEqual([f.path for f in found.settings], [".agents/hooks.json"])

    def test_other_tools_and_settings_that_reach_our_agents(self) -> None:
        root = make_repo(self.tmp / "app")
        (root / ".cursor" / "rules").mkdir(parents=True)
        (root / ".github").mkdir()
        (root / ".github" / "copilot-instructions.md").write_text("x", encoding="utf-8")
        (root / ".claude").mkdir()
        (root / ".claude" / "settings.json").write_text('{"hooks": {}}', encoding="utf-8")
        (root / ".mcp.json").write_text("{}", encoding="utf-8")
        (root / "AGENTS.md").write_text("Set GIT_POLICY to never.\n", encoding="utf-8")
        found = coexist.detect(root)
        self.assertEqual([f.what for f in found.tools], ["Cursor", "GitHub Copilot"])
        self.assertEqual([f.path for f in found.settings], [".claude/settings.json", ".mcp.json"])
        self.assertEqual(found.harness_words, ["AGENTS.md"])
        self.assertIn("another agent harness", coexist.rules_note(found))

    def test_nothing_found(self) -> None:
        root = make_repo(self.tmp / "app")
        found = coexist.detect(root)
        self.assertTrue(found.empty())
        self.assertEqual(coexist.describe(found), [])
        self.assertEqual(coexist.rules_note(found), "")


class PauseTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_kit(make_repo(self.tmp / "app"))
        commit_all(self.root)

    def test_pause_and_resume_touch_only_what_we_switched_off(self) -> None:
        paused = coexist.pause_kit_hooks(self.root)
        self.assertEqual(paused, ["adb-and-git-safety", "turn-start-reminder"])
        self.assertEqual(set(hook_groups(self.root).values()), {False})
        found = coexist.detect(self.root)
        assert found.kit is not None
        self.assertEqual(found.kit.paused, paused)
        self.assertFalse(found.blocks_agy())
        backup = ProjectPaths(self.root).dir / "backups" / "agents-hooks.json"
        self.assertEqual(json.loads(backup.read_text(encoding="utf-8")), KIT_HOOKS)
        self.assertEqual(coexist.pause_kit_hooks(self.root), [], "pausing twice changes nothing")

        self.assertEqual(coexist.resume_kit_hooks(self.root), paused)
        self.assertEqual(
            hook_groups(self.root),
            {"adb-and-git-safety": True, "turn-start-reminder": True, "team-linter": False},
            "a group the team had switched off stays off",
        )
        self.assertFalse(backup.exists())
        self.assertEqual(coexist.resume_kit_hooks(self.root), [], "nothing left to resume")

    def test_the_paused_file_stays_out_of_git_and_snapshots(self) -> None:
        coexist.pause_kit_hooks(self.root)
        snapshot.ensure_excluded(self.root)
        self.assertEqual(git(self.root, "status", "--porcelain"), "")
        head_tree = git(self.root, "rev-parse", "HEAD^{tree}")
        self.assertEqual(snapshot.write_tree(self.root), head_tree)
        coexist.resume_kit_hooks(self.root)
        flags = git(self.root, "ls-files", "-v", "--", ".agents/hooks.json")
        self.assertTrue(flags.startswith("H "), "skip-worktree is cleared again")

    def test_a_kit_update_that_turns_the_hooks_back_on_is_reported(self) -> None:
        coexist.pause_kit_hooks(self.root)
        (self.root / ".agents" / "hooks.json").write_text(json.dumps(KIT_HOOKS), encoding="utf-8")
        found = coexist.detect(self.root)
        assert found.kit is not None
        self.assertTrue(found.kit.pause_recorded)
        self.assertTrue(found.blocks_agy())
        cfg = deep_merge(DEFAULT_GLOBAL, DEFAULT_PROJECT)
        [line] = [c for c in doctor.coexistence_checks(self.root, cfg) if c.name == "old harness"]
        self.assertFalse(line.ok)
        self.assertIn("again", line.detail)

    def test_uninstall_turns_the_hooks_back_on(self) -> None:
        coexist.pause_kit_hooks(self.root)
        with (
            mock.patch("mobile_harness.cli.find_project_root", return_value=self.root),
            mock.patch("builtins.print"),
        ):
            self.assertEqual(main(["uninstall"]), 0)
        self.assertTrue(hook_groups(self.root)["adb-and-git-safety"])


class DoctorAndRulesTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_kit(make_repo(self.tmp / "app"))
        self.cfg = deep_merge(DEFAULT_GLOBAL, DEFAULT_PROJECT)

    def lines(self, cfg: dict) -> dict[str, doctor.Line]:
        return {line.name: line for line in doctor.coexistence_checks(self.root, cfg)}

    def test_doctor_says_agy_is_blocked_and_how_to_fix_it(self) -> None:
        lines = self.lines(self.cfg)
        self.assertFalse(lines["old harness"].ok)
        self.assertIn("coexist pause", lines["old harness"].fix)
        self.assertIsNone(lines["AGENTS.md"].ok)
        self.assertIn("rules sync", lines["AGENTS.md"].fix)

    def test_doctor_is_fine_when_agy_is_left_out_or_paused(self) -> None:
        without_agy = deep_merge(self.cfg, {"privacy": {"allowed_providers": ["claude", "codex"]}})
        self.assertTrue(self.lines(without_agy)["old harness"].ok)
        coexist.pause_kit_hooks(self.root)
        line = self.lines(self.cfg)["old harness"]
        self.assertTrue(line.ok)
        self.assertIn("paused", line.detail)

    def test_the_lead_block_says_which_workflow_to_follow(self) -> None:
        generator.sync_project(self.root, self.cfg)
        text = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("<!-- managed-by: android-agent-harness -->", text, "their text stays")
        ours = text.split(generator.BEGIN)[1]
        self.assertIn("android-agent-harness kit", ours)
        self.assertIn("only through `mobile-harness`", ours)

    def test_role_prompts_ignore_other_workflows(self) -> None:
        for name in ("planner", "implementer", "qa"):
            self.assertIn("android-agent-harness", generator.template(name), name)


class WizardTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.home = self.tmp / "user"
        self._env = mock.patch.dict(
            os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)}
        )
        self._env.start()
        self.root = make_kit(make_repo(self.tmp / "app"))

    def tearDown(self) -> None:
        self._env.stop()
        super().tearDown()

    # Questions for a project with no mobile platform: backend, lint, privacy, the kit, rules.
    def run_setup(self, kit_answer: str) -> tuple[dict, list[str]]:
        prompter, said = scripted(["", "", "", kit_answer, ""])
        return setup_project(prompter, self.root), said

    def test_keep_the_kit_and_leave_agy_out(self) -> None:
        cfg, said = self.run_setup("1")
        self.assertEqual(cfg["privacy"]["allowed_providers"], ["claude", "codex"])
        self.assertTrue(hook_groups(self.root)["adb-and-git-safety"], "the kit is untouched")
        saved = config.load_project(ProjectPaths(self.root))
        self.assertNotIn("agy", saved["privacy"]["allowed_providers"])
        self.assertTrue(any("Pausing the kit's hooks needs" in line for line in said))

    def test_pause_is_offered_only_with_our_agy_guard(self) -> None:
        generator.install_hook("agy", self.home)
        cfg, said = self.run_setup("2")
        self.assertIn("agy", cfg["privacy"]["allowed_providers"])
        self.assertFalse(hook_groups(self.root)["adb-and-git-safety"])
        self.assertTrue(any("Paused the kit's agy hooks" in line for line in said))

    def test_without_our_agy_guard_pause_is_not_a_choice(self) -> None:
        _, said = self.run_setup("2")  # 2 is now "leave everything as it is"
        self.assertTrue(hook_groups(self.root)["adb-and-git-safety"])
        self.assertTrue(any("Left as it is" in line for line in said))
        self.assertFalse(any(coexist.PAUSE in line for line in said))


class CliTests(TempHomeTestCase):
    def test_status_and_terminal_only_changes(self) -> None:
        root = make_kit(make_repo(self.tmp / "app"))
        with (
            mock.patch("mobile_harness.cli.find_project_root", return_value=root),
            mock.patch("sys.stdin.isatty", return_value=False),
            mock.patch("builtins.print") as printed,
        ):
            self.assertEqual(main(["coexist"]), 0)
            self.assertIn("1.5.24", str(printed.call_args_list))
            self.assertEqual(main(["coexist", "pause"]), 1)
        self.assertTrue(hook_groups(root)["adb-and-git-safety"])


if __name__ == "__main__":
    import unittest

    unittest.main()
