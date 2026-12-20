"""`doctor` reports what really runs: the guard's stamp, and warnings in the last line."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from mobile_harness import doctor
from mobile_harness.doctor import Line
from mobile_harness.guard import seen
from mobile_harness.guard.hook import run_hook
from mobile_harness.paths import global_state_dir

from .helpers import TempHomeTestCase

READ = json.dumps({"tool_name": "Read", "tool_input": {"file_path": "README.md"}})


class GuardSeenTests(TempHomeTestCase):
    def test_a_cli_that_never_called_the_guard_has_no_stamp(self) -> None:
        self.assertIsNone(seen.last("codex"))

    def test_the_hook_stamps_the_cli_that_called_it(self) -> None:
        run_hook("codex", READ, {"MOBILE_HARNESS_HOME": str(self.tmp / "home")})
        self.assertIsNotNone(seen.last("codex"))
        self.assertIsNone(seen.last("agy"))

    def test_a_bad_call_still_counts_as_the_cli_running_the_hook(self) -> None:
        run_hook("agy", "not json", {})
        self.assertIsNotNone(seen.last("agy"))

    def test_the_stamp_is_rewritten_at_most_once_an_hour(self) -> None:
        start = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
        seen.mark("claude", start)
        seen.mark("claude", start + timedelta(minutes=30))
        self.assertEqual(seen.last("claude"), start)
        seen.mark("claude", start + timedelta(hours=2))
        self.assertEqual(seen.last("claude"), start + timedelta(hours=2))

    def test_a_broken_stamp_file_is_ignored_and_replaced(self) -> None:
        path = global_state_dir() / "guard-seen.json"
        path.parent.mkdir(parents=True)
        path.write_text("{broken", encoding="utf-8")
        self.assertIsNone(seen.last("codex"))
        seen.mark("codex")
        self.assertIsNotNone(seen.last("codex"))

    def test_mark_never_raises(self) -> None:
        state = global_state_dir()
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text("a file where the folder should be", encoding="utf-8")
        seen.mark("codex")  # must not raise: the guard's answer comes first

    def test_age_reads_naturally(self) -> None:
        now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
        self.assertEqual(seen.age(now - timedelta(seconds=5), now), "1 min ago")
        self.assertEqual(seen.age(now - timedelta(hours=3), now), "3 h ago")
        self.assertEqual(seen.age(now - timedelta(days=4), now), "4 days ago")


class GuardLineTests(TempHomeTestCase):
    def test_missing_hook_is_a_problem(self) -> None:
        line = doctor.guard_line("codex", hooked=False)
        self.assertIs(line.ok, False)
        self.assertIn("rules sync --hooks", line.fix)

    def test_installed_but_never_run_is_a_warning_with_the_cli_s_own_fix(self) -> None:
        line = doctor.guard_line("codex", hooked=True)
        self.assertIsNone(line.ok)
        self.assertIn("has not run it yet", line.detail)
        self.assertIn("/hooks", line.fix)
        self.assertIn("local.properties", doctor.guard_line("agy", hooked=True).fix)

    def test_a_guard_the_cli_ran_is_ok(self) -> None:
        seen.mark("codex")
        line = doctor.guard_line("codex", hooked=True)
        self.assertIs(line.ok, True)
        self.assertIn("last ran it", line.detail)


class SummaryTests(TempHomeTestCase):
    def test_all_good_only_without_warnings(self) -> None:
        self.assertEqual(doctor.summary([Line(True, "a", "b")]), "All good.")

    def test_warnings_are_counted(self) -> None:
        text = doctor.summary([Line(True, "a", "b"), Line(None, "c", "d"), Line(None, "e", "f")])
        self.assertTrue(text.startswith("2 warning(s)."))
        self.assertNotIn("All good", text)

    def test_problems_come_first(self) -> None:
        text = doctor.summary([Line(False, "a", "b"), Line(None, "c", "d")])
        self.assertEqual(text, "1 problem(s), 1 warning(s).")
