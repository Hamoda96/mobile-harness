from __future__ import annotations

import time
import unittest

from mobile_harness.core.approvals import Approvals, digest, normalize
from mobile_harness.core.ledger import Ledger, Run, Usage
from mobile_harness.core.tasks import (
    Limits,
    Size,
    State,
    Task,
    TaskError,
    TaskStore,
    TaskType,
    escalate,
)
from mobile_harness.paths import ProjectPaths

from .helpers import TempHomeTestCase

LIMITS = Limits()


class StateMachineTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.store = TaskStore(ProjectPaths(self.tmp / "app").ensure())

    def new(self, size: Size = Size.M, task_type: TaskType = TaskType.FEATURE) -> Task:
        return self.store.create(
            "Add empty state to orders", "Show an empty state", task_type, size
        )

    def test_ids_and_one_active_task(self) -> None:
        task = self.new()
        self.assertEqual(task.id, "001-add-empty-state-to-orders")
        with self.assertRaises(TaskError):
            self.new()
        self.store.move(task, State.CANCELLED, LIMITS)
        self.assertEqual(self.new().id[:3], "002")

    def test_arabic_title_gets_a_number_id(self) -> None:
        task = self.store.create("زرار جديد", "طلب", TaskType.FEATURE, Size.S)
        self.assertEqual(task.id, "001")

    def test_medium_task_needs_a_checked_and_approved_plan(self) -> None:
        task = self.new()
        with self.assertRaises(TaskError):
            self.store.move(task, State.IMPLEMENTING, LIMITS)
        self.store.move(task, State.PLANNING, LIMITS)
        self.store.move(task, State.PLAN_READY, LIMITS)
        with self.assertRaises(TaskError):
            self.store.move(task, State.APPROVED, LIMITS)
        task.add_receipt("plan_check", "-", "PASS")
        self.store.move(task, State.APPROVED, LIMITS)
        self.assertEqual(task.counters["plan_version"], 1)

    def full_path_to_checking(self, task: Task) -> None:
        if task.size != Size.S:
            self.store.move(task, State.PLANNING, LIMITS)
            self.store.move(task, State.PLAN_READY, LIMITS)
            task.add_receipt("plan_check", "-", "PASS")
            self.store.move(task, State.APPROVED, LIMITS)
        self.store.move(task, State.IMPLEMENTING, LIMITS)
        self.store.move(task, State.CHECKING, LIMITS)

    def test_checks_must_pass_for_the_current_snapshot(self) -> None:
        task = self.new()
        self.full_path_to_checking(task)
        task.add_receipt("checks", "tree1", "PASS")
        with self.assertRaises(TaskError) as ctx:
            self.store.move(task, State.QA, LIMITS, tree="tree2")
        self.assertIn("older snapshot", str(ctx.exception))
        self.store.move(task, State.QA, LIMITS, tree="tree1")

    def test_medium_task_cannot_skip_qa(self) -> None:
        task = self.new()
        self.full_path_to_checking(task)
        task.add_receipt("checks", "t", "PASS")
        with self.assertRaises(TaskError):
            self.store.move(task, State.REVIEW_READY, LIMITS, tree="t")

    def test_small_task_skips_planner_and_qa(self) -> None:
        task = self.new(Size.S)
        self.full_path_to_checking(task)
        task.add_receipt("checks", "t", "PASS")
        self.store.move(task, State.REVIEW_READY, LIMITS, tree="t")
        with self.assertRaises(TaskError):
            self.store.move(task, State.CLOSED, LIMITS)
        task.verified_by = "user"
        self.store.move(task, State.CLOSED, LIMITS)
        self.assertIsNone(self.store.active())
        history = self.store.paths.history.read_text(encoding="utf-8")
        self.assertIn("closed", history)
        self.assertIn("device test: user", history)

    def test_escalation_forces_qa(self) -> None:
        task = self.new(Size.S)
        self.full_path_to_checking(task)
        self.assertTrue(escalate(task, "new Room entity without a migration"))
        task.add_receipt("checks", "t", "PASS")
        with self.assertRaises(TaskError):
            self.store.move(task, State.REVIEW_READY, LIMITS, tree="t")
        self.store.move(task, State.QA, LIMITS, tree="t")

    def test_limits(self) -> None:
        task = self.new()
        self.store.move(task, State.PLANNING, LIMITS)
        for _ in range(LIMITS.question_rounds):
            self.store.move(task, State.AWAITING_ANSWERS, LIMITS)
            self.store.move(task, State.PLANNING, LIMITS)
        with self.assertRaises(TaskError):
            self.store.move(task, State.AWAITING_ANSWERS, LIMITS)

    def test_fix_attempts_and_qa_rounds_are_capped(self) -> None:
        task = self.new()
        self.full_path_to_checking(task)
        for _ in range(LIMITS.build_fix_attempts):
            self.store.move(task, State.IMPLEMENTING, LIMITS)
            self.store.move(task, State.CHECKING, LIMITS)
        with self.assertRaises(TaskError):
            self.store.move(task, State.IMPLEMENTING, LIMITS)
        self.store.move(task, State.BLOCKED, LIMITS, note="build keeps failing")
        self.assertEqual(task.blocked_from, State.CHECKING)
        with self.assertRaises(TaskError):
            self.store.move(task, State.REVIEW_READY, LIMITS)
        self.store.move(task, State.IMPLEMENTING, LIMITS)
        self.assertIsNone(task.blocked_from)

    def test_qa_fail_loop(self) -> None:
        task = self.new()
        self.full_path_to_checking(task)
        for round_no in range(LIMITS.qa_rounds + 1):
            task.add_receipt("checks", f"t{round_no}", "PASS")
            self.store.move(task, State.QA, LIMITS, tree=f"t{round_no}")
            task.add_receipt("qa", f"t{round_no}", "FAIL")
            with self.assertRaises(TaskError):
                self.store.move(task, State.REVIEW_READY, LIMITS, tree=f"t{round_no}")
            self.store.move(task, State.QA_FAILED, LIMITS)
            if round_no == LIMITS.qa_rounds:
                with self.assertRaises(TaskError):
                    self.store.move(task, State.IMPLEMENTING, LIMITS)
            else:
                self.store.move(task, State.IMPLEMENTING, LIMITS)
                self.store.move(task, State.CHECKING, LIMITS)

    def test_review_and_question_tasks(self) -> None:
        review = self.new(task_type=TaskType.REVIEW)
        with self.assertRaises(TaskError):
            self.store.move(review, State.PLANNING, LIMITS)
        self.store.move(review, State.QA, LIMITS)
        self.store.move(review, State.CANCELLED, LIMITS)
        question = self.new(task_type=TaskType.QUESTION)
        self.store.move(question, State.CLOSED, LIMITS)

    def test_upgrade_is_at_least_medium(self) -> None:
        self.assertEqual(self.new(Size.S, TaskType.UPGRADE).size, Size.M)

    def test_saved_task_round_trips(self) -> None:
        task = self.new()
        task.record_decision("continue_on_top", files=2)
        self.store.save(task)
        loaded = self.store.get(task.id)
        self.assertEqual(loaded, task)
        self.assertIs(type(loaded.state), State)

    def test_finished_task_is_moved_and_can_be_removed(self) -> None:
        task = self.new()
        self.store.move(task, State.CANCELLED, LIMITS)
        self.assertEqual([t.id for t in self.store.finished()], [task.id])
        self.store.remove(task)
        self.assertEqual(self.store.finished(), [])


class ApprovalTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.approvals = Approvals(self.tmp / "approvals")

    def test_normalization(self) -> None:
        self.assertEqual(normalize("command", "git   push  origin 'main'"), "git push origin main")
        self.assertEqual(digest("command", "git push"), digest("command", " git  push "))
        self.assertNotEqual(digest("command", "git push"), digest("edit", "git push"))

    def test_one_time_use(self) -> None:
        req = self.approvals.request("command", "git push origin main", "push needs you")
        self.assertEqual(
            self.approvals.request("command", "git push origin main", "again").id, req.id
        )
        self.assertFalse(self.approvals.consume("command", "git push origin main"))
        self.approvals.grant(req.id)
        self.assertEqual(self.approvals.pending(), [])
        self.assertFalse(self.approvals.consume("command", "git push origin dev"))
        self.assertTrue(self.approvals.consume("command", "git  push origin main"))
        self.assertFalse(self.approvals.consume("command", "git push origin main"))

    def test_expired_grant_is_refused(self) -> None:
        req = self.approvals.request("edit", "app/build.gradle.kts", "protected file")
        self.approvals.grant(req.id, ttl_s=1)
        time.sleep(1.2)
        self.assertFalse(self.approvals.consume("edit", "app/build.gradle.kts"))

    def test_multi_use_grant(self) -> None:
        req = self.approvals.request("edit", "./app/build.gradle.kts", "protected file")
        self.approvals.grant(req.id, uses=2)
        self.assertTrue(self.approvals.consume("edit", "app/build.gradle.kts"))
        self.assertTrue(self.approvals.consume("edit", "app/build.gradle.kts"))
        self.assertFalse(self.approvals.consume("edit", "app/build.gradle.kts"))

    def test_deny(self) -> None:
        req = self.approvals.request("command", "fastlane deliver", "store upload")
        self.assertTrue(self.approvals.deny(req.id))
        with self.assertRaises(KeyError):
            self.approvals.grant(req.id)


class LedgerTests(TempHomeTestCase):
    def test_totals_per_task(self) -> None:
        ledger = Ledger(self.tmp / "usage.jsonl")
        ledger.record(
            Run("001", "planner", "claude", "opus", "ok", 3.0, Usage(100, 50, 1000, 0, 0.1))
        )
        ledger.record(Run("001", "qa", "codex", None, "ok", 2.0, Usage(10, 5)))
        ledger.record(Run("002", "qa", "codex", None, "ok", 2.0, Usage(1, 1)))
        total = ledger.total("001")
        self.assertEqual(total.billable_tokens, 165)
        self.assertEqual(total.cache_read_tokens, 1000)
        self.assertAlmostEqual(total.cost_usd or 0, 0.1)
        self.assertEqual(len(ledger.runs()), 3)


if __name__ == "__main__":
    unittest.main()
