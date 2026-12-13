"""Evals: parts of the team turned off, task metrics, golden tasks, gate evals, reports."""

from __future__ import annotations

import io
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

from mobile_harness import cli, config
from mobile_harness.config.schema import DEFAULT_GLOBAL, DEFAULT_PROJECT, deep_merge, validate
from mobile_harness.core import flow, metrics
from mobile_harness.core.tasks import Size, State, Task, TaskType
from mobile_harness.evals import gates, runner, spec
from mobile_harness.evals import report as eval_report
from mobile_harness.paths import ProjectPaths

from . import test_flow as tf
from .helpers import TempHomeTestCase, git, make_repo

FAKE_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"  # split so this file does not look like a secret


class AblationTests(tf.FlowTestCase):
    project_cfg = {"eval": {"off": ["planner", "qa"]}}

    def test_medium_task_without_planner_and_qa(self) -> None:
        self.start(Size.M)
        self.team.implementer.append(tf.edit((tf.THEME, "val dark = true\n")))
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.state(), State.REVIEW_READY)
        self.assertEqual(self.roles(), ["implementer"])
        task = self.harness().store.require_active()
        self.assertEqual(task.ablated, ["planner", "qa"])
        self.assertIn("No written plan", self.team.prompts["implementer"][0])
        self.assertIn(
            "Eval run: turned off planner, qa", flow.review_report(self.harness()).message
        )


class ChecksOffTests(tf.FlowTestCase):
    project_cfg = {"eval": {"off": ["checks"]}}

    def test_checks_are_skipped_and_say_so(self) -> None:
        self.start()
        self.team.implementer.append(tf.edit(("README.md", f"key = {FAKE_KEY}\n")))
        result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        task = self.harness().store.require_active()
        self.assertEqual(task.state, State.REVIEW_READY)
        self.assertEqual(task.latest_receipt("checks")["status"], "SKIPPED")
        self.assertIn("SKIPPED (turned off for this eval run)", result.message)


class NoAblationTests(tf.FlowTestCase):
    def test_normal_tasks_cannot_skip_anything(self) -> None:
        self.start(Size.M)
        task = self.harness().store.require_active()
        self.assertEqual(task.ablated, [])
        self.team.planner.append(tf.PLAN)
        flow.run_pipeline(self.harness())
        self.assertEqual(self.state(), State.PLAN_READY)

    def test_unknown_part_is_a_config_problem(self) -> None:
        cfg = deep_merge(deep_merge(DEFAULT_GLOBAL, DEFAULT_PROJECT), {"eval": {"off": ["lunch"]}})
        self.assertIn("eval.off has an unknown part: lunch", validate(cfg))


class MetricsTests(tf.FlowTestCase):
    def test_closed_task_writes_its_numbers(self) -> None:
        self.start()
        self.team.implementer.append(tf.edit(("README.md", "# My app\n")))
        flow.run_pipeline(self.harness())
        self.assertTrue(flow.tested(self.harness(), "not_tested").ok)
        self.assertTrue(flow.close(self.harness()).ok)
        items = metrics.load(ProjectPaths(self.root).metrics)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["state"], "closed")
        self.assertEqual(item["tokens"], 1100)
        self.assertEqual(item["tokens_by_provider"], {"agy": 1100})
        self.assertEqual(item["tokens_by_role"], {"implementer": 1100})
        self.assertEqual((item["qa_fails"], item["rework_after_pass"]), (0, 0))
        self.assertTrue(item["reached_review"])
        text = metrics.text(items)
        self.assertIn("sent back after it was ready 0 times", text)

    def test_counts_from_history(self) -> None:
        task = Task(id="t1", title="x", request="x", type=TaskType.FEATURE, size=Size.M)
        task.history = [
            {"from": "checking", "to": "implementing"},
            {"from": "qa", "to": "qa_failed"},
            {"from": "qa", "to": "review_ready"},
        ]
        task.decisions = [{"what": "change_request"}, {"what": "answers"}]
        runs = [
            {
                "provider": "claude",
                "role": "planner",
                "status": "ok",
                "usage": {"input_tokens": 50},
            },
            {"provider": "codex", "role": "qa", "status": "limit", "usage": {"output_tokens": 7}},
        ]
        item = metrics.task_metrics(task, runs)
        self.assertEqual((item["check_fails"], item["qa_fails"]), (1, 1))
        self.assertEqual(item["rework_after_pass"], 1)
        self.assertEqual(item["tokens"], 57)
        self.assertEqual(item["failed_runs"], 1)
        summary = metrics.summary([item, {**item, "tokens": 3}])
        self.assertEqual(summary["median_tokens"], 30.0)
        self.assertEqual(summary["tokens_by_provider"], {"claude": 100, "codex": 14})


TASK_TOML = """
fixture = "tiny"
platform = "android"
type = "{type}"
size = "{size}"
title = "Say hello"
request = "Make the README say hello."
answers = "English only."
locales = ["en", "ar"]

[[verify]]
about = "says hello"
file = "README.md"
contains = "hello"

[[verify]]
about = "notes untouched"
file = "NOTES.md"
unchanged = true

[[defect]]
patch = "defects/secret.patch"
expect = "looks like it contains a secret"
about = "a key in the code"

[[defect]]
patch = "defects/weaker.patch"
level = "flag"
expect = "lost assertions"
about = "a weaker test"
"""


class EvalSuiteCase(TempHomeTestCase):
    """A tiny evals folder: one fixture, one golden task with defects and a solution."""

    def make_suite(self, type_: str = "feature", size: str = "S") -> Path:
        root = self.tmp / "evals"
        fixture = root / "fixtures" / "tiny"
        (fixture / "tests").mkdir(parents=True)
        (fixture / "README.md").write_text("# App\n", encoding="utf-8")
        (fixture / "NOTES.md").write_text("notes\n", encoding="utf-8")
        (fixture / "tests" / "test_app.py").write_text(
            "def test_app():\n    assertEqual(1, 1)\n    assertEqual(2, 2)\n", encoding="utf-8"
        )
        folder = root / "tasks" / "tiny-hello"
        (folder / "defects").mkdir(parents=True)
        (folder / "task.toml").write_text(TASK_TOML.format(type=type_, size=size), encoding="utf-8")
        work = make_repo(self.tmp / "scratch")
        for path in fixture.rglob("*"):
            if path.is_file():
                target = work / path.relative_to(fixture)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(path.read_bytes())
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "base")

        def patch(name: str, rel: str, text: str) -> None:
            (work / rel).write_text(text, encoding="utf-8")
            git(work, "add", "-A")
            diff = git(work, "diff", "--cached") + "\n"
            (folder / name).write_text(diff, encoding="utf-8")
            git(work, "reset", "-q")
            git(work, "checkout", "-q", "--", ".")

        patch("solution.patch", "README.md", "# App\n\nhello\n")
        patch("defects/secret.patch", "README.md", f"# App\n\nkey = {FAKE_KEY}\n")
        patch("defects/weaker.patch", "tests/test_app.py", "def test_app():\n    pass\n")
        return root


class SpecTests(EvalSuiteCase):
    def test_loads_a_golden_task(self) -> None:
        root = self.make_suite()
        [task] = spec.load_all(root)
        self.assertEqual(task.id, "tiny-hello")
        self.assertEqual((task.type, task.size), (TaskType.FEATURE, Size.S))
        self.assertEqual([v.kind for v in task.verify], ["contains", "unchanged"])
        self.assertEqual([d.level for d in task.defects], ["fail", "flag"])
        self.assertIsNotNone(task.solution)
        self.assertEqual(task.locales, ["en", "ar"])

    def test_problems_name_the_file(self) -> None:
        root = self.make_suite()
        path = root / "tasks" / "tiny-hello" / "task.toml"
        text = path.read_text(encoding="utf-8")
        broken = {
            "fixture 'nope'": text.replace('fixture = "tiny"', 'fixture = "nope"'),
            "needs a relative file": text.replace(
                'file = "README.md"\ncontains', 'file = "/etc/passwd"\ncontains'
            ),
            "level must be fail or flag": text.replace('level = "flag"', 'level = "maybe"'),
            "'XL' is not a valid Size": text.replace('size = "S"', 'size = "XL"'),
            "needs verify checks or defects": text.split("[[verify]]")[0],
        }
        for expected, content in broken.items():
            path.write_text(content, encoding="utf-8")
            with self.assertRaises(spec.SpecError) as caught:
                spec.load(path, root)
            self.assertIn(expected, str(caught.exception))
            self.assertIn("task.toml", str(caught.exception))

    def test_finding_the_folder_and_tasks(self) -> None:
        root = self.make_suite()
        self.assertEqual(spec.find_root(self.tmp), root)
        self.assertEqual(spec.find_root(self.tmp, str(root)), root.resolve())
        with self.assertRaises(spec.SpecError):
            spec.find_root(self.tmp / "nowhere")
        with self.assertRaises(spec.SpecError) as caught:
            spec.load_all(root, ["missing"])
        self.assertIn("No golden task named missing", str(caught.exception))


class GateTests(EvalSuiteCase):
    def test_defects_are_caught_and_the_solution_passes(self) -> None:
        root = self.make_suite()
        said: list[str] = []
        results = gates.run(spec.load_all(root), say=said.append)
        outcomes = {r.case: r.outcome for r in results}
        self.assertEqual(
            outcomes, {"solution": "passed", "secret": "caught", "weaker": "caught"}, results
        )
        self.assertEqual(results[0].case, "solution", "the good change runs first")
        text = gates.summary(results)
        self.assertIn("caught 2 of 2 known bad changes, and passed 1 of 1 good ones", text)

    def test_a_warning_the_good_change_shows_too_is_not_a_catch(self) -> None:
        root = self.make_suite()
        folder = root / "tasks" / "tiny-hello"
        toml = folder / "task.toml"
        toml.write_text(
            toml.read_text(encoding="utf-8").replace(
                'expect = "lost assertions"', 'expect = "test-tampering"'
            ),
            encoding="utf-8",
        )
        # The good change also edits the test (without weakening it).
        (folder / "solution.patch").write_text(
            (folder / "defects" / "weaker.patch")
            .read_text(encoding="utf-8")
            .replace(
                "+    pass",
                "+    assertEqual(1, 1)\n+    assertEqual(2, 2)\n+    assertEqual(3, 3)",
            ),
            encoding="utf-8",
        )
        results = {r.case: r for r in gates.run(spec.load_all(root), say=lambda _: None)}
        self.assertEqual(results["weaker"].outcome, "missed")

    def test_a_patch_that_does_not_apply_is_skipped(self) -> None:
        root = self.make_suite()
        (root / "tasks" / "tiny-hello" / "solution.patch").write_text(
            "--- a/none\n+++ b/none\n@@ -1 +1 @@\n-x\n+y\n", encoding="utf-8"
        )
        results = {r.case: r for r in gates.run(spec.load_all(root), say=lambda _: None)}
        self.assertEqual(results["solution"].outcome, "skipped")
        self.assertIn("could not run here", gates.summary(list(results.values())))


class RunnerTests(EvalSuiteCase):
    def setUp(self) -> None:
        super().setUp()
        self.team = tf.Team(Path("."))
        self.registry = {
            "claude": tf.FakeProvider("claude", "anthropic", self.team),
            "codex": tf.FakeProvider("codex", "openai", self.team),
            "agy": tf.FakeProvider("agy", "google", self.team),
        }

    def run_suite(self, variants: list[str], size: str = "S") -> list[dict[str, Any]]:
        root = self.make_suite(size=size)
        out = self.tmp / "results" / "r.jsonl"
        results = runner.run(
            spec.load_all(root),
            [runner.VARIANTS[v] for v in variants],
            provider="claude",
            out_file=out,
            setup="minimal",
            say=lambda _: None,
            registry=self.registry,
        )
        self.assertEqual(len(metrics.load(out)), len(results))
        return results

    def test_a_passing_run_and_a_failing_one(self) -> None:
        apps: list[Path] = []

        def write(text: str) -> Any:
            def apply(root: Path) -> dict[str, Any]:
                app = apps[-1]
                (app / "README.md").write_text(text, encoding="utf-8")
                return {
                    "status": "done",
                    "summary": "Done.",
                    "files_changed": ["README.md"],
                    "tests_added": [],
                    "could_not": [],
                    "notes": [],
                }

            return apply

        real_open = flow.Harness.open

        def track(start: Path | None = None, **kw: Any) -> flow.Harness:
            h = real_open(start, **kw)
            apps.append(h.root)
            return h

        self.team.implementer += [write("# App\n\nhello\n"), write("# App\n\nbye\n")]
        from unittest import mock

        with mock.patch.object(flow.Harness, "open", side_effect=track):
            results = self.run_suite(["team", "bare"])
        self.assertEqual([r["variant"] for r in results], ["team", "bare"])
        self.assertEqual([r["passed"] for r in results], [True, False])
        self.assertEqual(results[0]["outcome"], "ready")
        self.assertEqual(results[0]["tokens"], 1100)
        self.assertEqual(results[1]["ablated"], list(runner.VARIANTS["bare"].off))
        self.assertEqual(results[1]["verify"][0]["status"], "fail")
        # bare uses one provider for every role: the implementer ran on claude.
        self.assertEqual([p for p, _ in self.team.calls], ["agy", "claude"])

    def test_the_users_part_is_scripted(self) -> None:
        apps: list[Path] = []
        real_open = flow.Harness.open

        def track(start: Path | None = None, **kw: Any) -> flow.Harness:
            h = real_open(start, **kw)
            apps.append(h.root)
            return h

        def write(root: Path) -> dict[str, Any]:
            (apps[-1] / "README.md").write_text("# hello\n", encoding="utf-8")
            return tf.edit()(apps[-1]) | {"files_changed": ["README.md"]}

        self.team.planner += [tf.QUESTIONS, tf.PLAN]
        self.team.implementer.append(write)
        self.team.qa.append(tf.QA_PASS)
        from unittest import mock

        with mock.patch.object(flow.Harness, "open", side_effect=track):
            [result] = self.run_suite(["team"], size="M")
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["question_rounds"], 1)
        self.assertIn("English only.", self.team.prompts["planner"][1])
        self.assertEqual(self.team.calls[-1], ("codex", "qa"))


class VerifyTests(TempHomeTestCase):
    def test_each_kind(self) -> None:
        app = make_repo(self.tmp / "app")
        (app / "a.txt").write_text("Hello world\n", encoding="utf-8")
        git(app, "add", "-A")
        git(app, "commit", "-q", "-m", "x")
        (app / "a.txt").write_text("Hello there\n", encoding="utf-8")

        def check(kind: str, value: str = "", file: str = "a.txt") -> str:
            return runner.verify(app, spec.Verify("x", kind, file=file, value=value))[0]

        self.assertEqual(check("contains", "there"), "ok")
        self.assertEqual(check("contains", "world"), "fail")
        self.assertEqual(check("not_contains", "world"), "ok")
        self.assertEqual(check("matches", r"^Hello \w+$"), "ok")
        self.assertEqual(check("exists"), "ok")
        self.assertEqual(check("absent", file="b.txt"), "ok")
        self.assertEqual(check("unchanged"), "fail")
        self.assertEqual(check("contains", "x", file="missing.txt"), "fail")
        ok = spec.Verify("x", "run", run=[sys.executable, "-c", "print('fine')"])
        self.assertEqual(runner.verify(app, ok), ("ok", "fine"))
        bad = spec.Verify("x", "run", run=[sys.executable, "-c", "raise SystemExit(3)"])
        self.assertEqual(runner.verify(app, bad)[0], "fail")
        script = spec.Verify("x", "run", run=["./gradlew", "test"])
        self.assertEqual(runner.verify(app, script), ("error", "./gradlew is not in the app"))
        tool = spec.Verify("x", "run", run=["no-such-tool-here"])
        self.assertEqual(runner.verify(app, tool)[0], "error")


class ReportTests(TempHomeTestCase):
    def test_tables(self) -> None:
        def item(task: str, variant: str, passed: bool | None, tokens: int) -> dict[str, Any]:
            return {
                "task": task,
                "variant": variant,
                "passed": passed,
                "tokens": tokens,
                "wall_minutes": 10,
                "qa_fails": 1 if variant == "team" else 0,
                "outcome": "ready",
                "harness": "1.0.0",
            }

        items = [
            item("a", "team", True, 100_000),
            item("b", "team", True, 120_000),
            item("a", "bare", False, 40_000),
            item("b", "bare", None, 30_000),
        ]
        out = self.tmp / "r.jsonl"
        for entry in items:
            metrics.record(out, entry)
        text = eval_report.markdown(eval_report.load([self.tmp]))
        self.assertIn("| team | 2/2 (100%) | 110k | 10.0 | 2 | 0 | 0 |", text)
        self.assertIn("| bare | 0/1 (0%) | 35k |", text)
        self.assertIn("| a | 1/1, 100k | 0/1, 40k |", text)
        self.assertIn("4 runs, mobile-harness 1.0.0.", text)
        self.assertIn("No eval results yet", eval_report.markdown([]))


class CliTests(EvalSuiteCase):
    def test_list_and_report(self) -> None:
        root = self.make_suite()
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(["eval", "list", "--dir", str(root)]), 0)
            self.assertEqual(cli.main(["eval", "report", "--dir", str(root)]), 0)
            self.assertEqual(cli.main(["eval", "run", "--dir", str(root), "--variant", "x"]), 1)
        text = out.getvalue()
        self.assertIn("tiny-hello (android, feature S): Say hello", text)
        self.assertIn("2 checks, 2 known bad changes", text)
        self.assertIn("No eval results yet", text)
        self.assertIn("Unknown variant: x", text)

    def test_metrics_command(self) -> None:
        app = make_repo(self.tmp / "app")
        paths = ProjectPaths(app).ensure()
        config.save_project(DEFAULT_PROJECT, paths)
        metrics.record(paths.metrics, {"task": "001-x", "size": "S", "state": "closed"})
        out = io.StringIO()
        import os

        here = Path.cwd()
        os.chdir(app)
        try:
            with redirect_stdout(out):
                self.assertEqual(cli.main(["metrics", "--json"]), 0)
        finally:
            os.chdir(here)
        data = json.loads(out.getvalue())
        self.assertEqual(data["summary"]["closed"], 1)
