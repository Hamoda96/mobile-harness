"""Flutter: the project model, the import graph, the zero-token checks and the detectors."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any
from unittest import mock

from mobile_harness import proc
from mobile_harness.core import flow, snapshot
from mobile_harness.core.tasks import Size
from mobile_harness.detectors.base import build_context
from mobile_harness.doctor import project_checks
from mobile_harness.platforms.flutter import checks
from mobile_harness.platforms.flutter import doctor as flutter_doctor
from mobile_harness.platforms.flutter import project as flutter_project
from mobile_harness.platforms.flutter.graph import DartGraph
from mobile_harness.platforms.flutter.project import Sdk
from mobile_harness.platforms.ios import simulator
from mobile_harness.platforms.results import CheckResult
from mobile_harness.scan import scan
from mobile_harness.setup.prompts import Prompter
from mobile_harness.setup.wizard import setup_project

from . import test_flow as flow_tests
from .helpers import TempHomeTestCase, git, make_repo

PUBSPEC = """name: shop
description: A shop.
environment:
  sdk: ^3.8.0
dependencies:
  flutter:
    sdk: flutter
  core:
    path: packages/core
dev_dependencies:
  flutter_test:
    sdk: flutter
  build_runner: ^2.4.0
  freezed: ^3.0.0
flutter:
  generate: true
"""
FILES = {
    ".gitignore": ".dart_tool/\nbuild/\n",
    "pubspec.yaml": PUBSPEC,
    "l10n.yaml": "arb-dir: lib/l10n\ntemplate-arb-file: app_en.arb\n",
    "lib/main.dart": (
        "import 'package:flutter/material.dart';\nimport 'package:core/core.dart';\n"
        "import 'src/cart.dart';\n\nvoid main() {}\n"
    ),
    "lib/src/cart.dart": "part 'cart.g.dart';\n\nclass Cart {\n  int total() => 0;\n}\n",
    "lib/src/cart.g.dart": "part of 'cart.dart';\n",
    "lib/src/price.dart": (
        "import 'package:core/core.dart'\n    if (dart.library.io) 'io_price.dart';\n\n"
        "int price() => 1;\n"
    ),
    "lib/src/io_price.dart": "int ioPrice() => 1;\n",
    "lib/src/orphan.dart": "int orphan() => 1;\n",
    "lib/home.dart": "import 'package:flutter_gen/gen_l10n/app_localizations.dart';\n",
    "lib/l10n/app_en.arb": json.dumps({"@@locale": "en", "title": "Shop", "@title": {}}),
    "lib/l10n/app_ar.arb": json.dumps({"@@locale": "ar", "title": "متجر"}, ensure_ascii=False),
    "test/cart_test.dart": "import 'package:shop/src/cart.dart';\n\nvoid main() {}\n",
    "test/price_test.dart": "import 'package:shop/src/price.dart';\n\nvoid main() {}\n",
    "test/home_test.dart": "import '../lib/home.dart';\n\nvoid main() {}\n",
    "test/helpers.dart": "import 'package:shop/src/cart.dart';\n",
    "packages/core/pubspec.yaml": "name: core\nenvironment:\n  sdk: ^3.8.0\n",
    "packages/core/lib/core.dart": "export 'src/money.dart';\n",
    "packages/core/lib/src/money.dart": "class Money {}\n",
    "packages/core/test/money_test.dart": "import 'package:core/core.dart';\n\nvoid main() {}\n",
    "android/app/src/main/kotlin/com/shop/MainActivity.kt": "class MainActivity\n",
    "ios/Runner/AppDelegate.swift": "class AppDelegate {}\n",
}
CONFIG = json.dumps({"configVersion": 2, "packages": []})
REAL_RUN = proc.run  # git keeps working while the Flutter tools are faked
BAT = ".bat" if sys.platform == "win32" else ""


def write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def shop(root: Path) -> Path:
    write(root, FILES)
    write(root, {".dart_tool/package_config.json": CONFIG})
    write(root, {"packages/core/.dart_tool/package_config.json": CONFIG})
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    return root


def result(stdout: str = "", code: int = 0, stderr: str = "") -> proc.Result:
    return proc.Result([], code, stdout, stderr, 0.1)


def diagnostic(
    file: str, line: int, severity: str = "ERROR", code: str = "x", kind: str = ""
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "type": kind or ("COMPILE_TIME_ERROR" if severity == "ERROR" else "STATIC_WARNING"),
        "location": {"file": file, "range": {"start": {"offset": 0, "line": line, "column": 1}}},
        "problemMessage": f"Problem {code}.",
    }


def events(*items: dict[str, Any]) -> str:
    return "\n".join(json.dumps(item) for item in items) + "\n"


def started(test_id: int, name: str, url: str = "", line: int | None = None) -> dict[str, Any]:
    return {
        "type": "testStart",
        "test": {"id": test_id, "name": name, "url": url or None, "line": line},
    }


def done(test_id: int, outcome: str = "success", skipped: bool = False) -> dict[str, Any]:
    return {"type": "testDone", "testID": test_id, "result": outcome, "skipped": skipped}


class FakeFlutter:
    """Answers dart and flutter commands from a script, and records them."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.calls: list[tuple[list[str], str]] = []
        self.diagnostics: list[dict[str, Any]] = []
        self.analyze_output: str | None = None
        self.unformatted: list[str] = []
        self.formatted_before: dict[str, bool] = {}
        self.sample_formatted = True
        self.test_output: dict[str, tuple[str, int]] = {}
        self.goldens: list[str] = []  # images a test run writes, relative to the package
        self.builds: dict[str, proc.Result] = {}

    def __call__(self, argv: list[str], **kw: Any) -> proc.Result:
        if argv[0] not in ("dart", "flutter"):
            return REAL_RUN(argv, **kw)
        cwd = Path(kw.get("cwd") or self.root)
        self.calls.append((argv, cwd.as_posix()))
        assert kw.get("env", {}).get("FLUTTER_SUPPRESS_ANALYTICS") == "true", argv
        command = argv[1:3]
        if command[0] == "analyze":
            output = self.analyze_output
            if output is None:
                output = json.dumps({"version": 1, "diagnostics": self.diagnostics})
            return result(output, 3 if self.diagnostics else 0)
        if command[0] == "format":
            stdin_name = next((a for a in argv if a.startswith("--stdin-name=")), "")
            if stdin_name:
                path = stdin_name.split("=", 1)[1]
                return result("", 0 if self.formatted_before.get(path) else 1)
            files = [a for a in argv[2:] if not a.startswith("-")]
            if not any(f in self.unformatted for f in files):
                return result("", 0 if self.sample_formatted or files == self.unformatted else 1)
            changed = [f for f in files if f in self.unformatted]
            return result("".join(f"Changed {f}\n" for f in changed), 1)
        if command[0] == "test":
            for rel in self.goldens:
                image = cwd / rel
                image.parent.mkdir(parents=True, exist_ok=True)
                image.write_bytes(b"png")
            folder = cwd.relative_to(self.root).as_posix() if cwd != self.root else ""
            output, code = self.test_output.get(folder, (events({"type": "done"}), 0))
            return result(output, code)
        if command[0] == "build":
            return self.builds.get(command[1], result("Built build/app.apk"))
        raise AssertionError(f"unexpected command {argv}")

    def commands(self) -> list[str]:
        return [" ".join(argv[1:3]) for argv, _ in self.calls]


class ShopCase(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = shop(make_repo(self.tmp / "shop")).resolve()
        project = flutter_project.load(self.root)
        assert project is not None
        self.project = project
        self.base = snapshot.write_tree(self.root)

    def context(self) -> Any:
        return build_context(self.root, self.base, snapshot.write_tree(self.root))

    def changes(self) -> list[tuple[str, str]]:
        return [(c.path, c.status) for c in self.context().changes]


class ProjectTests(ShopCase):
    def test_packages_and_their_files(self) -> None:
        write(self.root, {"lib/fake/pubspec.yaml": "name: fake\n"})
        project = flutter_project.load(self.root)
        assert project is not None
        self.assertEqual(
            [(p.name, p.dir, p.flutter) for p in project.packages],
            [("shop", "", True), ("core", "packages/core", False)],
        )
        self.assertEqual(project.package_for("packages/core/lib/core.dart").name, "core")
        self.assertEqual(project.package_for("lib/main.dart").name, "shop")
        plain = make_repo(self.tmp / "plain")
        write(plain, {"pubspec.yaml": "name: plain\nenvironment:\n  sdk: ^3.8.0\n"})
        self.assertIsNone(flutter_project.load(plain))

    def test_workspace_members_use_the_root_packages(self) -> None:
        write(self.root, {"packages/ui/pubspec.yaml": "name: ui\nresolution: workspace\n"})
        project = flutter_project.load(self.root)
        assert project is not None
        ui = project.by_name()["ui"]
        self.assertTrue(ui.workspace_member)
        found = flutter_project.package_config(self.root, ui)
        self.assertEqual(found, self.root / ".dart_tool" / "package_config.json")

    def test_the_sdk_fvm_first(self) -> None:
        with mock.patch.object(flutter_project.shutil, "which", return_value=None):
            self.assertIsNone(flutter_project.find_sdk(self.root))
        write(self.root, {".fvmrc": json.dumps({"flutter": "3.35.4"})})
        self.assertEqual(flutter_project.fvm_version(self.root), "3.35.4")
        with mock.patch.object(flutter_project.shutil, "which", return_value="/opt/fvm"):
            sdk = flutter_project.find_sdk(self.root)
        assert sdk is not None
        self.assertEqual(
            (sdk.flutter, sdk.dart, sdk.label),
            (["/opt/fvm", "flutter"], ["/opt/fvm", "dart"], "FVM 3.35.4"),
        )
        local = self.root / ".fvm" / "flutter_sdk"
        write(
            local,
            {
                f"bin/flutter{BAT}": "",
                f"bin/dart{BAT}": "",
                "bin/cache/flutter.version.json": json.dumps({"frameworkVersion": "3.35.4"}),
            },
        )
        sdk = flutter_project.find_sdk(self.root)
        assert sdk is not None
        self.assertEqual(sdk.label, "FVM (.fvm/flutter_sdk)")
        self.assertEqual(sdk.dart, [str(local / "bin" / f"dart{BAT}")])
        self.assertEqual(flutter_project.sdk_version(sdk), "3.35.4")

    def test_the_sdk_on_path(self) -> None:
        home = self.tmp / "flutter"
        write(home, {f"bin/flutter{BAT}": "", f"bin/dart{BAT}": "", "version": "3.24.0\n"})
        flutter = str(home / "bin" / f"flutter{BAT}")
        with mock.patch.object(flutter_project.shutil, "which", return_value=flutter):
            sdk = flutter_project.find_sdk(self.root)
        assert sdk is not None
        self.assertEqual(sdk.flutter, [flutter])
        self.assertEqual(Path(sdk.dart[0]).name, f"dart{BAT}")
        self.assertEqual(flutter_project.sdk_version(sdk), "3.24.0")

    def test_translations(self) -> None:
        config = flutter_project.l10n(self.root, self.project.app)
        self.assertEqual(
            (config.arb_dir, config.template, config.configured), ("lib/l10n", "app_en.arb", True)
        )
        core = flutter_project.l10n(self.root, self.project.by_name()["core"])
        self.assertEqual((core.arb_dir, core.configured), ("packages/core/lib/l10n", False))
        names = {
            "app_en.arb": "en",
            "intl_pt_BR.arb": "pt_BR",
            "app_zh_Hant_TW.arb": "zh_Hant_TW",
            "app-ar.arb": "ar",
            "strings.arb": "",
        }
        for name, locale in names.items():
            self.assertEqual(flutter_project.arb_locale(name), locale, name)


class GraphTests(ShopCase):
    def test_what_a_change_reaches(self) -> None:
        graph = DartGraph(self.project)
        reached = graph.reached({"packages/core/lib/src/money.dart"})
        for path in (
            "packages/core/lib/core.dart",
            "packages/core/test/money_test.dart",
            "lib/main.dart",
            "lib/src/price.dart",
            "test/price_test.dart",
        ):
            self.assertIn(path, reached)
        self.assertNotIn("test/cart_test.dart", reached)
        generated = graph.reached({"lib/src/cart.g.dart"})
        self.assertIn("lib/src/cart.dart", generated, "a part and its library are one unit")
        self.assertIn("test/cart_test.dart", generated)
        self.assertIn("lib/src/io_price.dart", graph.users)  # the conditional import
        self.assertEqual(graph.l10n_users, {"lib/home.dart"})
        self.assertEqual(graph.reached({"lib/home.dart"}), {"lib/home.dart", "test/home_test.dart"})
        self.assertIsNone(graph.resolve("lib/main.dart", "dart:async"))
        self.assertIsNone(graph.resolve("lib/main.dart", "package:http/http.dart"))
        self.assertIsNone(graph.resolve("main.dart", "../outside.dart"))


class PlanTests(ShopCase):
    def plan(self, **kw: Any) -> checks.FlutterPlan:
        return checks.plan_checks(self.project, self.changes(), **kw)

    def test_a_change_in_lib(self) -> None:
        write(self.root, {"lib/src/cart.dart": "class Cart {}\n", "lib/src/cart.g.dart": "// x\n"})
        plan = self.plan()
        self.assertTrue(plan.analyze)
        self.assertEqual(plan.format, ["lib/src/cart.dart"], "generated files are not formatted")
        self.assertEqual(plan.tests, {"": ["test/cart_test.dart"]})
        self.assertFalse(plan.android or plan.ios)
        self.assertEqual(
            plan.tasks,
            ["dart analyze", "dart format on 1 file(s)", "flutter test .: 1 test file(s)"],
        )

    def test_setup_and_translations(self) -> None:
        write(self.root, {"pubspec.yaml": PUBSPEC + "\n", "lib/l10n/app_en.arb": "{}"})
        plan = self.plan()
        self.assertEqual(plan.setup, {""})
        self.assertEqual(plan.tests, {"": []}, "the app's setup changed: all of its tests")
        self.assertIn("test/home_test.dart", plan.reached, "ARB files reach the l10n users")
        write(
            self.root,
            {"pubspec.yaml": PUBSPEC, "lib/l10n/app_en.arb": FILES["lib/l10n/app_en.arb"]},
        )
        write(self.root, {"packages/core/pubspec.yaml": "name: core\n"})
        self.assertEqual(self.plan().tests, {"packages/core": []})

    def test_native_code_and_the_definition_of_done(self) -> None:
        write(
            self.root,
            {
                "android/app/src/main/kotlin/com/shop/MainActivity.kt": "class Main\n",
                "ios/Runner/AppDelegate.swift": "class Delegate {}\n",
            },
        )
        plan = self.plan()
        self.assertEqual(
            plan.tasks, ["flutter build apk --debug", "flutter build ios --simulator --debug"]
        )
        self.assertEqual(self.plan(build=False).tasks, [])
        write(self.root, {"lib/src/cart.dart": "class Cart {}\n"})
        self.assertEqual(self.plan(tests=False, style=False, build=False).tasks, ["dart analyze"])

    def test_many_changes_run_every_test(self) -> None:
        write(self.root, {f"lib/gen/f{n}.dart": "int x = 1;\n" for n in range(31)})
        write(self.root, {"lib/src/cart.dart": "class Cart {}\n"})
        self.assertEqual(self.plan().tests, {"": []})


class AnalyzeFormatTests(ShopCase):
    def setUp(self) -> None:
        super().setUp()
        write(
            self.root,
            {
                "lib/src/cart.dart": (
                    "part 'cart.g.dart';\n\nclass Cart {\n  int total() => 0;\n"
                    "  int count() => 0;\n}\n"
                ),
                "lib/src/new.dart": "int fresh() => 1;\n",
            },
        )
        self.fake = FakeFlutter(self.root)
        self.sdk = Sdk(["flutter"], ["dart"], "test")

    def analyze(self, **kw: Any) -> tuple[list[str], list[str]]:
        ctx = self.context()
        plan = checks.plan_checks(self.project, [(c.path, c.status) for c in ctx.changes], **kw)
        with mock.patch.object(checks.proc, "run", side_effect=self.fake):
            problems, notes = checks.analyze(self.project, plan, ctx, self.sdk, 60)
        return [p.short() for p in problems], notes

    def test_errors_in_reached_code_and_lints_on_added_lines(self) -> None:
        root = str(self.root)
        self.fake.diagnostics = [
            diagnostic(f"{root}/lib/src/cart.dart", 4, code="undefined_identifier"),
            diagnostic(f"{root}/lib/src/orphan.dart", 1, code="missing_return"),
            diagnostic(f"{root}/lib/src/cart.dart", 5, "WARNING", "unused_element"),
            diagnostic(f"{root}/lib/src/cart.dart", 4, "WARNING", "dead_code"),
            diagnostic(f"{root}/lib/src/new.dart", 1, "INFO", "prefer_const", "LINT"),
            diagnostic(f"{root}/lib/src/new.dart", 1, "INFO", "todo", "TODO"),
            diagnostic(f"{root}/lib/main.dart", 3, "ERROR", "my_rule", "LINT"),
        ]
        problems, notes = self.analyze()
        self.assertEqual(
            problems,
            [
                "[compile] lib/src/cart.dart:4 Problem undefined_identifier. "
                "(undefined_identifier)",
                "[lint] lib/src/cart.dart:5 Problem unused_element. (unused_element)",
                "[lint] lib/src/new.dart:1 Problem prefer_const. (prefer_const)",
                "[lint] lib/main.dart:3 Problem my_rule. (my_rule)",
            ],
        )
        self.assertEqual(len(notes), 1)
        self.assertIn("1 analyzer error(s) in code this change does not reach", notes[0])
        self.assertIn("lib/src/orphan.dart:1", notes[0])
        problems, _ = self.analyze(lint=False)
        self.assertEqual(len(problems), 2, "without lints only errors count")
        self.assertEqual(self.fake.calls[0][0], ["dart", "analyze", "--format=json"])

    def test_a_new_package_without_pub_get(self) -> None:
        write(self.root, {"pubspec.yaml": PUBSPEC.replace("  core:", "  http: ^1.0.0\n  core:")})
        self.fake.diagnostics = [
            diagnostic(f"{self.root}/lib/main.dart", 1, code="uri_does_not_exist")
            | {"problemMessage": "Target of URI doesn't exist: 'package:http/http.dart'."}
        ]
        problems, _ = self.analyze()
        self.assertIn("Run `flutter pub get` after changing pubspec.yaml.", problems[0])
        self.fake.analyze_output = "Oops: the analysis server crashed"
        problems, _ = self.analyze()
        self.assertEqual(
            problems,
            ["[environment] dart analyze could not run: Oops: the analysis server crashed"],
        )

    def format(self) -> list[str]:
        ctx = self.context()
        plan = checks.plan_checks(self.project, [(c.path, c.status) for c in ctx.changes])
        with mock.patch.object(checks.proc, "run", side_effect=self.fake):
            problems, _ = checks.format_check(self.project, plan, ctx, self.sdk)
        return [p.short() for p in problems]

    def test_formatting_only_where_the_project_formats(self) -> None:
        self.fake.unformatted = ["lib/src/cart.dart", "lib/src/new.dart"]
        self.fake.formatted_before = {"lib/src/cart.dart": True}
        self.assertEqual(
            self.format(),
            [
                "[style] not formatted: run `dart format lib/src/cart.dart`",
                "[style] not formatted: run `dart format lib/src/new.dart`",
            ],
        )
        self.assertTrue(
            any("--stdin-name=lib/src/cart.dart" in argv for argv, _ in self.fake.calls)
        )
        self.fake.formatted_before = {}
        self.fake.sample_formatted = False
        self.assertEqual(self.format(), [], "the project does not format its code")


class TestEventTests(ShopCase):
    def parse(self, text: str, folder: str = "") -> checks.SuiteRun:
        return checks.parse_test_events(text, checks._Paths(self.root), folder)

    def test_failures_loads_and_goldens(self) -> None:
        url = (self.root / "test" / "cart_test.dart").as_uri()
        load_error = (
            f'Failed to load "{self.root}/test/price_test.dart": Compilation failed for '
            f"testPath={self.root}/test/price_test.dart: lib/src/price.dart:3:12: Error: "
            "Undefined name 'cost'.\n  int price() => cost;\n"
        )
        widget = "\n".join(
            [
                "══╡ EXCEPTION CAUGHT BY FLUTTER TEST FRAMEWORK ╞════",
                "The following TestFailure was thrown running a test:",
                "Expected: exactly one matching candidate",
                '  Actual: _TextWidgetFinder:<Found 0 widgets with text "Pay">',
                "   Which: means none were found but one was expected",
            ]
        )
        golden = (
            "The following TestFailure was thrown running a test:\n"
            "Expected: one widget whose rasterized image matches golden image "
            '"goldens/cart.png"\n   Which: Golden "goldens/cart.png": Pixel test failed, '
            "2.71%, 1234px diff detected.\nFailure feedback can be found at /x/test/failures"
        )
        output = events(
            started(1, f"loading {self.root}/test/price_test.dart"),
            {"type": "error", "testID": 1, "error": load_error},
            done(1, "error"),
            started(2, "adds", url, 5),
            {"type": "error", "testID": 2, "error": "Expected: <4>\n  Actual: <3>\n"},
            done(2, "failure"),
            started(3, "Cart shows pay", url, 9),
            {"type": "print", "testID": 3, "messageType": "print", "message": widget},
            {"type": "error", "testID": 3, "error": "Test failed. See exception logs above."},
            done(3, "failure"),
            started(4, "Cart golden", url, 20),
            {"type": "print", "testID": 4, "messageType": "print", "message": golden},
            {"type": "error", "testID": 4, "error": "Test failed. See exception logs above."},
            done(4, "failure"),
            started(5, "skipped", url, 30),
            done(5, "success", skipped=True),
            {"type": "done", "success": False},
        )
        run = self.parse("not json\n" + output)
        self.assertEqual(
            [p.short() for p in run.problems],
            [
                "[compile] lib/src/price.dart:3 Undefined name 'cost'.",
                "[test] test/cart_test.dart:5 adds failed: Expected: <4> / Actual: <3>",
                "[test] test/cart_test.dart:9 Cart shows pay failed: Expected: exactly one "
                'matching candidate / Actual: _TextWidgetFinder:<Found 0 widgets with text "Pay"> '
                "/ Which: means none were found but one was expected",
            ],
        )
        self.assertEqual(
            run.goldens,
            [
                'Cart golden: Golden "goldens/cart.png": Pixel test failed, 2.71%, 1234px diff '
                "detected."
            ],
        )
        relative = events(
            started(1, "loading test/money_test.dart"),
            {
                "type": "error",
                "testID": 1,
                "error": "Failed to load: test/money_test.dart:2:1: Error: x",
            },
            done(1, "error"),
        )
        self.assertEqual(
            [p.short() for p in self.parse(relative, "packages/core").problems],
            ["[compile] packages/core/test/money_test.dart:2 x"],
        )


class RunTests(ShopCase):
    def setUp(self) -> None:
        super().setUp()
        self.fake = FakeFlutter(self.root)
        write(self.root, {"lib/src/cart.dart": "part 'cart.g.dart';\n\nclass Cart {}\n"})
        sdk = Sdk(["flutter"], ["dart"], "flutter on PATH")
        patchers = [
            mock.patch.object(checks.proc, "run", side_effect=self.fake),
            mock.patch.object(checks, "find_sdk", return_value=sdk),
            mock.patch.object(simulator, "on_mac", return_value=False),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def check(self, done: tuple[str, ...] = ("compile", "lint", "impacted_tests", "style")) -> Any:
        cfg = {"checks": {"definition_of_done": list(done)}}
        outcome = checks.check(self.root, self.context(), cfg, timeout_s=60, wait_for_lock_s=5)
        assert outcome is not None
        return outcome

    def test_a_passing_run_moves_golden_pictures_out(self) -> None:
        url = (self.root / "test" / "cart_test.dart").as_uri()
        golden = 'Golden "goldens/cart.png": Pixel test failed, 1.00%, 9px diff detected.'
        self.fake.test_output[""] = (
            events(
                started(1, "cart golden", url, 4),
                {"type": "error", "testID": 1, "error": golden},
                done(1, "failure"),
            ),
            1,
        )
        self.fake.goldens = ["test/failures/cart_testImage.png"]
        outcome = self.check()
        self.assertEqual(outcome.status, "PASS", outcome.summary())
        self.assertIn("All checks passed (3 steps)", outcome.summary())
        self.assertIn("Note: Flutter SDK: flutter on PATH.", outcome.summary())
        self.assertFalse((self.root / "test" / "failures").exists(), "the repo stays as checked")
        moved = checks.state_dir(self.root) / "golden-failures" / "app" / "test" / "failures"
        self.assertTrue((moved / "cart_testImage.png").exists())
        assert outcome.screenshots is not None
        self.assertEqual(outcome.screenshots["status"], "DIFFERENT")
        self.assertIn(
            "Golden images differ in 1 test(s): cart golden", outcome.screenshots["message"]
        )
        test_call = next((argv, cwd) for argv, cwd in self.fake.calls if argv[1] == "test")
        self.assertEqual(
            test_call,
            (
                ["flutter", "test", "--no-pub", "--reporter", "json", "test/cart_test.dart"],
                self.root.as_posix(),
            ),
        )
        self.assertEqual(
            self.fake.commands()[:2], ["analyze --format=json", "format --output=none"]
        )

    def test_compile_errors_stop_before_the_tests(self) -> None:
        self.fake.diagnostics = [diagnostic(f"{self.root}/lib/src/cart.dart", 3)]
        outcome = self.check()
        self.assertEqual(outcome.status, "FAIL")
        self.assertNotIn("test --no-pub", " ".join(self.fake.commands()))
        self.assertIn("Tests and builds did not run", outcome.summary())

    def test_failing_tests_and_no_tests(self) -> None:
        url = (self.root / "test" / "cart_test.dart").as_uri()
        self.fake.test_output[""] = (
            events(
                started(1, "total", url, 7),
                {"type": "error", "testID": 1, "error": "Expected: <1>\n  Actual: <0>\n"},
                done(1, "failure"),
            ),
            1,
        )
        outcome = self.check()
        self.assertEqual(outcome.status, "FAIL")
        self.assertEqual(
            [p.short() for p in outcome.problems],
            ["[test] test/cart_test.dart:7 total failed: Expected: <1> / Actual: <0>"],
        )
        self.fake.test_output[""] = ("", checks.NO_TESTS_RAN)
        outcome = self.check()
        self.assertEqual(outcome.status, "PASS")
        self.assertIn("No tests ran in the app.", outcome.notes)

    def test_packages_must_be_fetched(self) -> None:
        (self.root / ".dart_tool" / "package_config.json").unlink()
        outcome = self.check()
        self.assertEqual(outcome.status, "ENVIRONMENT")
        self.assertIn("run `flutter pub get`", outcome.problems[0].message)
        self.assertEqual(self.fake.calls, [])

    def test_native_builds(self) -> None:
        kotlin = self.root / "android/app/src/main/kotlin/com/shop/MainActivity.kt"
        write(self.root, {"ios/Runner/AppDelegate.swift": "class Delegate {}\n"})
        kotlin.write_text('class Main {\n  val x: Int = ""\n}\n', encoding="utf-8")
        self.fake.builds["apk"] = result(
            f"e: file://{kotlin.as_posix()}:2:16 Type mismatch: inferred type is String\n"
            "FAILURE: Build failed with an exception.",
            1,
        )
        outcome = self.check()
        self.assertEqual(outcome.status, "FAIL")
        self.assertEqual(
            [p.short() for p in outcome.problems],
            [
                "[compile] android/app/src/main/kotlin/com/shop/MainActivity.kt:2 Type "
                "mismatch: inferred type is String"
            ],
        )
        self.assertIn(checks.OFF_MAC, outcome.notes)
        with mock.patch.object(simulator, "on_mac", return_value=True):
            self.fake.builds["apk"] = result("Built")
            outcome = self.check()
        self.assertEqual(outcome.status, "PASS", outcome.summary())
        self.assertIn("build ios", " | ".join(self.fake.commands()))

    def test_no_flutter_on_this_computer(self) -> None:
        with mock.patch.object(checks, "find_sdk", return_value=None):
            outcome = self.check()
        self.assertEqual(outcome.status, "ENVIRONMENT")
        self.assertEqual(outcome.problems[0].message, checks.NO_SDK)


class ArbTests(ShopCase):
    def findings(self) -> list[str]:
        return [f"{f.file}: {f.message}" for f in checks.arb_parity(self.context(), self.project)]

    def test_new_strings_need_every_translation(self) -> None:
        english = {"@@locale": "en", "title": "Shop", "pay": "Pay", "@pay": {}}
        write(self.root, {"lib/l10n/app_en.arb": json.dumps(english)})
        self.assertEqual(self.findings(), ["lib/l10n/app_ar.arb: Missing translations: pay."])
        arabic = {"@@locale": "ar", "title": "متجر", "pay": "ادفع"}
        write(self.root, {"lib/l10n/app_ar.arb": json.dumps(arabic, ensure_ascii=False)})
        self.assertEqual(self.findings(), [])

    def test_the_template_without_l10n_yaml(self) -> None:
        write(
            self.root,
            {
                "lib/i18n/intl_en.arb": json.dumps({"hello": "Hi"}),
                "lib/i18n/intl_fr.arb": json.dumps({"hello": "Salut"}),
            },
        )
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "intl")
        self.base = snapshot.write_tree(self.root)
        write(self.root, {"lib/i18n/intl_fr.arb": json.dumps({"hello": "Salut", "bye": "Ciao"})})
        self.assertEqual(self.findings(), [], "only the template's new strings count")
        write(self.root, {"lib/i18n/intl_en.arb": json.dumps({"hello": "Hi", "bye": "Bye"})})
        write(self.root, {"lib/i18n/intl_fr.arb": json.dumps({"hello": "Salut"})})
        self.assertEqual(self.findings(), ["lib/i18n/intl_fr.arb: Missing translations: bye."])


class DoctorScanSetupTests(ShopCase):
    def test_doctor(self) -> None:
        write(self.root, {".fvmrc": json.dumps({"flutter": "3.35.4"})})
        with mock.patch.object(flutter_project.shutil, "which", return_value=None):
            [missing] = flutter_doctor.run(self.root)
        self.assertFalse(missing.ok)
        self.assertEqual(missing.fix, "Install FVM, then run: fvm install 3.35.4")
        sdk = Sdk(["flutter"], ["dart"], "flutter on PATH", self.tmp / "sdk")
        write(self.tmp / "sdk", {"version": "3.38.1\n"})
        (self.root / "packages/core/.dart_tool/package_config.json").unlink()
        with mock.patch.object(flutter_doctor, "find_sdk", return_value=sdk):
            lines = {c.name: c for c in flutter_doctor.run(self.root)}
        self.assertEqual(lines["Flutter"].detail, "Flutter 3.38.1 (flutter on PATH)")
        self.assertIsNone(lines["Flutter version"].ok)
        self.assertIn("pins 3.35.4", lines["Flutter version"].detail)
        self.assertIsNone(lines["Dart packages"].ok, "only a package's own folder is missing")
        self.assertEqual(lines["Dart packages"].detail, "not fetched in packages/core")
        with mock.patch.object(flutter_doctor, "find_sdk", return_value=sdk):
            text = "\n".join(line.render() for line in project_checks(self.root))
        self.assertIn("Flutter 3.38.1", text)

    def test_scan_and_setup(self) -> None:
        text = scan(self.root, {})
        self.assertIn("## Flutter", text)
        self.assertIn("- Packages: shop (root), core (packages/core)", text)
        self.assertIn(
            "- Translations: ARB files in lib/l10n (ar, en), template app_en.arb. After "
            "changing them run `flutter gen-l10n`",
            text,
        )
        self.assertIn("- Code generation: build_runner (freezed)", text)
        self.assertIn("- Tests: 5 test files", text)
        self.assertIn("- Native code: Android (android/), iOS (ios/)", text)
        said: list[str] = []
        asked: list[str] = []

        def ask(question: str) -> str:
            asked.append(question)
            return ""

        home = str(self.tmp / "user")
        sdk = Sdk(["flutter"], ["dart"], "flutter on PATH")
        with (
            mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home}),
            mock.patch.object(flutter_project, "find_sdk", return_value=sdk),
        ):
            cfg = setup_project(Prompter(ask=ask, say=said.append), self.root)
        self.assertEqual(cfg["project"]["platforms"], ["flutter"])
        self.assertEqual(cfg["locales"]["supported"], ["en", "ar"])
        self.assertTrue(any(line.startswith("Flutter checks use flutter on PATH") for line in said))
        self.assertTrue(any("the Dart lints" in question for question in asked))


class FlowTests(flow_tests.FlowTestCase):
    project_cfg = {"project": {"platforms": ["flutter"]}}

    def test_the_flutter_checks_run_in_the_pipeline(self) -> None:
        write(
            self.root,
            {
                "pubspec.yaml": PUBSPEC,
                "lib/l10n/app_en.arb": json.dumps({"title": "Shop"}),
                "lib/l10n/app_ar.arb": json.dumps({"title": "متجر"}, ensure_ascii=False),
            },
        )
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "flutter")
        seen: list[list[str]] = []

        def fake_check(root: Path, ctx: Any, cfg: dict[str, Any], **_: Any) -> CheckResult:
            seen.append([c.path for c in ctx.changes])
            plan = checks.FlutterPlan(analyze=True)
            outcome = CheckResult("PASS", plan, [], 1.0, unit="steps")
            outcome.screenshots = {
                "status": "DIFFERENT",
                "message": "Golden images differ.",
                "folders": [],
            }
            return outcome

        self.start(Size.S)
        english = json.dumps({"title": "Shop", "pay": "Pay"})
        self.team.implementer.append(flow_tests.edit(("lib/l10n/app_en.arb", english)))
        with mock.patch.object(flow.flutter_checks, "check", side_effect=fake_check):
            result = flow.run_pipeline(self.harness())
        self.assertTrue(result.ok, result.message)
        self.assertEqual(seen, [["lib/l10n/app_en.arb"]])
        h = self.harness()
        task = h.store.require_active()
        receipt = task.latest_receipt("checks")
        self.assertEqual(receipt["builds"], {"Flutter": "PASS"})
        self.assertEqual(receipt["screenshots"]["message"], "Golden images differ.")
        findings = h.load_json(task, "findings.json")
        self.assertIn(
            ("i18n", "lib/l10n/app_ar.arb"), [(f["detector"], f["file"]) for f in findings]
        )
