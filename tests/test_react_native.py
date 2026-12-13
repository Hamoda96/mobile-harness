"""React Native: the project model, the import graph, the zero-token checks and the
detectors."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any
from unittest import mock

from mobile_harness import proc
from mobile_harness.core import flow, snapshot
from mobile_harness.core.tasks import Size
from mobile_harness.detectors.base import build_context
from mobile_harness.doctor import project_checks
from mobile_harness.platforms import detect
from mobile_harness.platforms.ios import simulator
from mobile_harness.platforms.react_native import checks
from mobile_harness.platforms.react_native import doctor as rn_doctor
from mobile_harness.platforms.react_native import project as rn_project
from mobile_harness.platforms.react_native.graph import ImportGraph
from mobile_harness.platforms.results import CheckResult
from mobile_harness.scan import scan
from mobile_harness.setup.prompts import Prompter
from mobile_harness.setup.wizard import setup_project

from . import test_flow as flow_tests
from .helpers import TempHomeTestCase, git, make_repo

PACKAGE = {
    "name": "shop",
    "private": True,
    "scripts": {"test": "jest"},
    "dependencies": {
        "react-native": "0.82.1",
        "@react-navigation/native": "^7.0.0",
        "zustand": "^5.0.0",
        "i18next": "^25.0.0",
    },
    "devDependencies": {"typescript": "^5.9.0", "jest": "^30.0.0"},
    "jest": {"preset": "react-native"},
}
TSCONFIG = """{
  // the React Native template's
  "extends": "@react-native/typescript-config",
  "compilerOptions": {
    "paths": { "@/*": ["./src/*"], },
  },
}
"""
FILES = {
    ".gitignore": "node_modules/\n",
    "package.json": json.dumps(PACKAGE, indent=2),
    "package-lock.json": "{}\n",
    "tsconfig.json": TSCONFIG,
    "eslint.config.js": "module.exports = [];\n",
    ".prettierrc.js": "module.exports = {singleQuote: true};\n",
    "App.tsx": "import { Cart } from './src/cart';\nexport default function App() {}\n",
    "src/cart.ts": "import { price } from '@/price';\nexport const Cart = price;\n",
    "src/price.ts": "export const price = 1;\n",
    "src/Button.ios.tsx": "export const Button = 1;\n",
    "src/Button.android.tsx": "export const Button = 2;\n",
    "src/screen/index.tsx": "import { Button } from '../Button';\nexport default 1;\n",
    "src/orphan.ts": "export const orphan = 1;\n",
    "src/locales/en.json": json.dumps({"home": {"title": "Home"}}),
    "src/locales/ar.json": json.dumps({"home": {"title": "الرئيسية"}}, ensure_ascii=False),
    "__tests__/cart.test.ts": "import { Cart } from '../src/cart';\ntest('x', () => {});\n",
    "android/gradlew": "#!/bin/sh\n",
    "android/gradlew.bat": "@echo off\n",
    "android/app/src/main/java/com/shop/MainActivity.kt": "class MainActivity\n",
    "ios/Shop/AppDelegate.swift": "class AppDelegate {}\n",
}
TOOLS = {
    "typescript": {"tsc": "./bin/tsc"},
    "eslint": {"eslint": "./bin/eslint.js"},
    "prettier": "./bin/prettier.cjs",
    "jest": "./bin/jest.js",
}
REAL_RUN = proc.run  # git keeps working while the JavaScript tools are faked


def write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def install(root: Path) -> None:
    """A node_modules folder with the four tools (their command files only)."""
    for name, bin_field in TOOLS.items():
        manifest = {"name": name, "version": "1.2.3", "bin": bin_field}
        write(root, {f"node_modules/{name}/package.json": json.dumps(manifest)})
        targets = bin_field.values() if isinstance(bin_field, dict) else [bin_field]
        for target in targets:
            write(root, {f"node_modules/{name}/{target}": "// cli\n"})


def shop(root: Path) -> Path:
    write(root, FILES)
    install(root)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    return root


def result(stdout: str = "", code: int = 0, stderr: str = "") -> proc.Result:
    return proc.Result([], code, stdout, stderr, 0.1)


def assertion(
    name: str, status: str = "passed", message: str = "", line: int = 3
) -> dict[str, Any]:
    return {
        "fullName": name,
        "title": name,
        "status": status,
        "failureMessages": [message] if message else [],
        "location": {"line": line, "column": 1},
    }


class FakeNode:
    """Answers the JavaScript tools from a script, and records them."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.calls: list[list[str]] = []
        self.tsc = ""
        self.eslint: list[dict[str, Any]] = []
        self.unformatted: list[str] = []
        self.formatted_before: dict[str, bool] = {}
        self.sample_formatted = True
        self.jest: dict[str, Any] = {"numTotalTestSuites": 1, "testResults": []}
        self.builds: dict[str, proc.Result] = {}

    def __call__(self, argv: list[str], **kw: Any) -> proc.Result:
        name = Path(argv[1]).name if len(argv) > 1 else ""
        if argv[0] == "git":
            return REAL_RUN(argv, **kw)
        self.calls.append(argv)
        assert kw.get("env", {}).get("EXPO_NO_TELEMETRY") == "1", argv
        if argv[0] == "node" and name == "tsc":
            return result(self.tsc, 2 if self.tsc else 0)
        if argv[0] == "node" and name == "eslint.js":
            files = [a for a in argv[2:] if not a.startswith("-") and a != "json"]
            report = [
                item
                for item in self.eslint
                if any(item["filePath"].replace("\\", "/").endswith(f) for f in files)
            ]
            errors = any(m.get("severity") == 2 for item in report for m in item["messages"])
            return result(json.dumps(report), 1 if errors else 0)
        if argv[0] == "node" and name == "prettier.cjs":
            if "--stdin-filepath" in argv:
                path = argv[argv.index("--stdin-filepath") + 1]
                text = kw.get("input_text", "")
                return result(text if self.formatted_before.get(path) else text + " ", 0)
            files = argv[3:]
            if not any(f in self.unformatted for f in files):
                return result("", 0 if self.sample_formatted else 1)
            return result("".join(f"{f}\n" for f in files if f in self.unformatted), 1)
        if argv[0] == "node" and name == "jest.js":
            out = next(a for a in argv if a.startswith("--outputFile="))
            Path(out.split("=", 1)[1]).write_text(json.dumps(self.jest), encoding="utf-8")
            failed = any(s.get("status") == "failed" for s in self.jest["testResults"])
            return result("", 1 if failed else 0)
        if Path(argv[0]).name.startswith("gradlew"):
            return self.builds.get("android", result("BUILD SUCCESSFUL"))
        if argv[0] == "xcodebuild":
            return self.builds.get("ios", result("** BUILD SUCCEEDED **"))
        raise AssertionError(f"unexpected command {argv}")

    def tools(self) -> list[str]:
        return [
            Path(argv[1]).name if argv[0] == "node" else Path(argv[0]).stem for argv in self.calls
        ]


class ShopCase(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = shop(make_repo(self.tmp / "shop")).resolve()
        project = rn_project.load(self.root)
        assert project is not None
        self.project = project
        self.base = snapshot.write_tree(self.root)

    def context(self) -> Any:
        return build_context(self.root, self.base, snapshot.write_tree(self.root))

    def changes(self) -> list[tuple[str, str]]:
        return [(c.path, c.status) for c in self.context().changes]


class ProjectTests(ShopCase):
    def test_the_project(self) -> None:
        project = self.project
        self.assertEqual(project.manager, "npm")
        self.assertFalse(project.expo)
        self.assertTrue(project.android and project.ios)
        self.assertFalse(project.cng)
        self.assertTrue(project.typescript and project.eslint and project.prettier)
        self.assertTrue(project.jest)
        script = rn_project.tool(self.root, "typescript", "tsc")
        self.assertEqual(script, self.root / "node_modules/typescript/bin/tsc")
        self.assertEqual(
            rn_project.tool(self.root, "jest"), self.root / "node_modules/jest/bin/jest.js"
        )
        self.assertIsNone(rn_project.tool(self.root, "vitest"))
        self.assertEqual(rn_project.package_version(self.root, "jest"), "1.2.3")

    def test_expo_prebuild_and_yarn(self) -> None:
        package = {**PACKAGE, "dependencies": {"expo": "~54.0.0", "react-native": "0.81.4"}}
        write(
            self.root,
            {
                "package.json": json.dumps(package),
                "yarn.lock": "",
                ".gitignore": "node_modules/\n/android\n/ios\n",
            },
        )
        (self.root / "package-lock.json").unlink()
        project = rn_project.load(self.root)
        assert project is not None
        self.assertTrue(project.expo and project.cng)
        self.assertEqual(project.manager, "yarn")
        self.assertEqual(detect.detect(self.root).platforms, ["react-native"])

    def test_node_versions(self) -> None:
        self.assertTrue(rn_project.satisfies("22.11.0", ">=18"))
        self.assertFalse(rn_project.satisfies("16.20.0", ">= 18"))
        self.assertTrue(rn_project.satisfies("20.1.0", "^20.0.0"))
        self.assertFalse(rn_project.satisfies("22.1.0", "20.x"))
        self.assertTrue(rn_project.satisfies("22.1.0", "18 || 20 || 22"))
        self.assertTrue(rn_project.satisfies("20.1.0", "lts/*"))
        self.assertIsNone(rn_project.satisfies("20.1.0", "something odd"))
        write(self.root, {".nvmrc": "v20.11.1\n"})
        self.assertEqual(rn_project.wanted_node(self.root), "20.11.1")

    def test_translation_files(self) -> None:
        self.assertEqual(rn_project.locale_of("src/locales/en.json"), "en")
        self.assertEqual(rn_project.locale_of("locales/pt-BR/common.json"), "pt-BR")
        self.assertEqual(rn_project.locale_of("app.json"), "")
        self.assertEqual(rn_project.locale_of("src/config.json"), "")
        groups = rn_project.translation_files(
            [
                "src/locales/en.json",
                "src/locales/ar.json",
                "i18n/en/common.json",
                "i18n/ar/common.json",
                "i18n/fr/common.json",
                "data/de.json",  # one language only: not a group
                "app.json",
            ]
        )
        self.assertEqual(
            groups,
            {
                "src/locales/*.json": ["src/locales/ar.json", "src/locales/en.json"],
                "i18n/*/common.json": [
                    "i18n/ar/common.json",
                    "i18n/en/common.json",
                    "i18n/fr/common.json",
                ],
            },
        )


class GraphTests(ShopCase):
    def test_what_a_change_reaches(self) -> None:
        graph = ImportGraph(self.root)
        self.assertEqual(
            graph.reached({"src/price.ts"}),
            {"src/price.ts", "src/cart.ts", "App.tsx", "__tests__/cart.test.ts"},
        )
        self.assertEqual(
            graph.reached({"src/Button.ios.tsx"}), {"src/Button.ios.tsx", "src/screen/index.tsx"}
        )
        self.assertEqual(graph.reached({"src/orphan.ts"}), {"src/orphan.ts"})


class PlanTests(ShopCase):
    def plan(self, **kw: Any) -> checks.RnPlan:
        return checks.plan_checks(self.project, self.changes(), **kw)

    def test_a_change_in_the_app_code(self) -> None:
        write(self.root, {"src/price.ts": "export const price = 2;\n"})
        plan = self.plan()
        self.assertTrue(plan.typecheck)
        self.assertIn("App.tsx", plan.reached)
        self.assertEqual(plan.lint, ["src/price.ts"])
        self.assertEqual(plan.format, ["src/price.ts"])
        self.assertEqual(plan.tests, ["src/price.ts"])
        self.assertFalse(plan.android or plan.ios or plan.setup)
        self.assertEqual(
            plan.tasks,
            [
                "tsc --noEmit",
                "eslint on 1 file(s)",
                "prettier on 1 file(s)",
                "jest: tests related to 1 file(s)",
            ],
        )

    def test_setup_native_and_the_definition_of_done(self) -> None:
        write(
            self.root,
            {
                "package-lock.json": '{"x": 1}\n',
                "android/app/src/main/java/com/shop/MainActivity.kt": "class Main\n",
                "ios/Shop/AppDelegate.swift": "class Delegate {}\n",
            },
        )
        plan = self.plan()
        self.assertTrue(plan.setup and plan.typecheck)
        self.assertEqual(plan.tests, [])
        self.assertTrue(plan.android and plan.ios)
        self.assertEqual(
            plan.tasks[-2:], ["gradlew app:assembleDebug", "xcodebuild (simulator, Debug)"]
        )
        self.assertEqual(self.plan(build=False, tests=False).tasks, ["tsc --noEmit"])

    def test_nothing_to_check(self) -> None:
        write(self.root, {"README.md": "# Shop\n"})
        self.assertEqual(self.plan().tasks, [])


class RunTests(ShopCase):
    def setUp(self) -> None:
        super().setUp()
        self.fake = FakeNode(self.root)
        patchers = [
            mock.patch.object(checks.proc, "run", side_effect=self.fake),
            mock.patch.object(checks, "node", return_value="node"),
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

    def test_a_passing_run(self) -> None:
        write(self.root, {"src/price.ts": "export const price = 2;\n"})
        outcome = self.check()
        self.assertEqual(outcome.status, "PASS", outcome.problems)
        self.assertEqual(outcome.notes[0], "Packages: npm.")
        self.assertEqual(self.fake.tools(), ["tsc", "eslint.js", "prettier.cjs", "jest.js"])
        jest = self.fake.calls[-1]
        self.assertIn("--ci", jest)
        self.assertEqual(jest[-2:], ["--findRelatedTests", "src/price.ts"])
        self.assertEqual(
            self.fake.calls[0][2:], ["--noEmit", "--pretty", "false", "-p", "tsconfig.json"]
        )

    def test_type_errors_in_reached_code_stop_the_run(self) -> None:
        write(self.root, {"src/price.ts": "export const price = '2';\n"})
        self.fake.tsc = (
            f"{self.root}/src/cart.ts(2,14): error TS2322: Type 'string' is not assignable to "
            "type 'number'.\n  The expected type comes from here.\n"
            "src/orphan.ts(1,1): error TS2304: Cannot find name 'x'.\n"
        )
        outcome = self.check()
        self.assertEqual(outcome.status, "FAIL")
        [problem] = outcome.problems
        self.assertEqual((problem.kind, problem.file, problem.line), ("compile", "src/cart.ts", 2))
        self.assertIn("(TS2322)", problem.message)
        self.assertTrue(any("first: src/orphan.ts:1" in note for note in outcome.notes))
        self.assertIn("Tests and builds did not run: fix the type errors first.", outcome.notes)
        self.assertNotIn("jest.js", self.fake.tools())

    def test_a_broken_tsconfig(self) -> None:
        write(self.root, {"src/price.ts": "export const price = 2;\n"})
        self.fake.tsc = (
            "error TS5083: Cannot read file "
            "'/x/node_modules/@react-native/typescript-config/tsconfig.json'.\n"
        )
        outcome = self.check()
        self.assertEqual(outcome.status, "ENVIRONMENT")
        self.assertIn("TS5083", outcome.problems[0].message)

    def test_lint_counts_on_added_lines_and_parse_errors(self) -> None:
        write(
            self.root,
            {
                "src/cart.ts": (
                    "import { price } from '@/price';\nexport const Cart = price;\nconst a = 1;\n"
                ),
                "src/fresh.ts": "export const = ;\n",
            },
        )
        self.fake.eslint = [
            {
                "filePath": str(self.root / "src/cart.ts"),
                "messages": [
                    {
                        "ruleId": "no-unused-vars",
                        "severity": 2,
                        "message": "'a' is unused.",
                        "line": 3,
                    },
                    {"ruleId": "eqeqeq", "severity": 1, "message": "Use ===.", "line": 1},
                    {"ruleId": None, "severity": 1, "message": "File ignored because ..."},
                ],
            },
            {
                "filePath": str(self.root / "src/fresh.ts"),
                "messages": [
                    {
                        "ruleId": None,
                        "fatal": True,
                        "severity": 2,
                        "message": "Parsing error: x",
                        "line": 1,
                    }
                ],
            },
        ]
        outcome = self.check(("lint", "style"))
        self.assertEqual(
            [(p.kind, p.file, p.line) for p in outcome.problems],
            [("lint", "src/cart.ts", 3), ("compile", "src/fresh.ts", 1)],
        )
        self.assertNotIn("tsc", self.fake.tools(), "types are checked only with compile")

    def test_formatting_only_where_the_project_formats(self) -> None:
        write(
            self.root,
            {
                "src/price.ts": 'export const price = "2";\n',
                "src/orphan.ts": 'export const orphan = "1";\n',
                "src/new.ts": 'export const fresh = "1";\n',
            },
        )
        self.fake.unformatted = ["src/price.ts", "src/orphan.ts", "src/new.ts"]
        self.fake.formatted_before = {"src/price.ts": True}
        outcome = self.check(("style",))
        self.assertEqual(sorted(p.file for p in outcome.problems), ["src/new.ts", "src/price.ts"])
        self.assertIn(
            "npx prettier --write src/new.ts",
            outcome.problems[0].message + outcome.problems[1].message,
        )
        self.fake.sample_formatted = False
        outcome = self.check(("style",))
        self.assertEqual([p.file for p in outcome.problems], ["src/price.ts"])

    def test_failing_tests_and_snapshots(self) -> None:
        write(self.root, {"src/price.ts": "export const price = 2;\n"})
        self.fake.jest = {
            "numTotalTestSuites": 2,
            "testResults": [
                {
                    "name": str(self.root / "__tests__/cart.test.ts"),
                    "status": "failed",
                    "message": "",
                    "assertionResults": [
                        assertion(
                            "cart totals",
                            "failed",
                            "Error: expect(received).toBe(expected)\n\nExpected: 3\n"
                            "Received: 2\n    at Object.<anonymous> (x.ts:2:1)",
                        ),
                        assertion(
                            "cart renders",
                            "failed",
                            "Error: expect(received).toMatchSnapshot()\n\n"
                            "Snapshot name: `cart renders 1`",
                            9,
                        ),
                        assertion("cart empty"),
                    ],
                },
                {
                    "name": str(self.root / "__tests__/broken.test.ts"),
                    "status": "failed",
                    "message": "  ● Test suite failed to run\n\n    SyntaxError: "
                    "Unexpected token (1:10)\n\n      at Parser ("
                    + str(self.root / "src/broken.ts")
                    + ":1:10)\n",
                    "assertionResults": [],
                },
            ],
        }
        outcome = self.check(("impacted_tests",))
        self.assertEqual(outcome.status, "FAIL")
        first, snapshot_failure, broken = outcome.problems
        self.assertEqual((first.file, first.line), ("__tests__/cart.test.ts", 3))
        self.assertIn("Expected: 3 / Received: 2", first.message)
        self.assertIn("npx jest -u __tests__/cart.test.ts", snapshot_failure.message)
        self.assertEqual((broken.kind, broken.file, broken.line), ("compile", "src/broken.ts", 1))
        self.assertIn("SyntaxError", broken.message)

    def test_no_related_tests(self) -> None:
        write(self.root, {"src/orphan.ts": "export const orphan = 2;\n"})
        self.fake.jest = {"numTotalTestSuites": 0, "testResults": []}
        outcome = self.check(("impacted_tests",))
        self.assertEqual(outcome.status, "PASS")
        self.assertIn("No tests are related to this change.", outcome.notes)

    def test_packages_must_be_installed(self) -> None:
        shutil.rmtree(self.root / "node_modules")
        write(self.root, {"src/price.ts": "export const price = 2;\n"})
        outcome = self.check()
        self.assertEqual(outcome.status, "ENVIRONMENT")
        self.assertEqual(outcome.problems[0].message, "Packages are not installed: run `npm ci`.")

    def test_native_builds(self) -> None:
        write(
            self.root,
            {
                "android/app/src/main/java/com/shop/MainActivity.kt": (
                    'class Main {\n  val x: Int = ""\n}\n'
                ),
                "ios/Shop/AppDelegate.swift": "class Delegate {}\n",
            },
        )
        kotlin = self.root / "android/app/src/main/java/com/shop/MainActivity.kt"
        self.fake.builds["android"] = result(
            f"e: file://{kotlin}:2:16 Type mismatch: inferred type is String but Int was expected\n"
            "> Task :app:compileDebugKotlin FAILED\n",
            1,
        )
        outcome = self.check()
        self.assertEqual(outcome.status, "FAIL")
        self.assertEqual(
            [(p.kind, p.file, p.line) for p in outcome.problems],
            [("compile", "android/app/src/main/java/com/shop/MainActivity.kt", 2)],
        )
        self.assertIn(checks.OFF_MAC, outcome.notes)
        self.assertEqual(self.fake.tools(), ["gradlew"])

    def test_no_node_on_this_computer(self) -> None:
        write(self.root, {"src/price.ts": "export const price = 2;\n"})
        with mock.patch.object(checks, "node", return_value=None):
            outcome = self.check()
        self.assertEqual(outcome.status, "ENVIRONMENT")
        self.assertEqual(outcome.problems[0].message, checks.NO_NODE)


class TranslationTests(ShopCase):
    def test_new_strings_need_every_translation(self) -> None:
        english = {
            "home": {"title": "Home", "subtitle": "Hi"},
            "items_one": "1",
            "items_other": "n",
        }
        arabic = {"home": {"title": "الرئيسية"}, "items_zero": "0", "items_other": "ن"}
        write(
            self.root,
            {
                "src/locales/en.json": json.dumps(english),
                "src/locales/ar.json": json.dumps(arabic, ensure_ascii=False),
            },
        )
        [finding] = checks.translations_parity(self.context())
        self.assertEqual((finding.detector, finding.file), ("i18n", "src/locales/ar.json"))
        self.assertEqual(finding.message, "Missing translations: home.subtitle.")


class DoctorScanSetupTests(ShopCase):
    def test_doctor(self) -> None:
        write(self.root, {".nvmrc": "20\n"})
        with (
            mock.patch.object(rn_doctor, "node", return_value="node"),
            mock.patch.object(rn_doctor.proc, "run", return_value=result("v18.19.0\n")),
        ):
            lines = {c.name: c for c in rn_doctor.run(self.root)}
        self.assertFalse(lines["Node.js"].ok)
        self.assertEqual(lines["Node.js"].detail, "Node 18.19.0, but the project asks for 20")
        self.assertEqual(
            lines["JavaScript packages"].detail,
            "installed; checks use TypeScript 1.2.3, ESLint 1.2.3, Prettier 1.2.3, Jest 1.2.3",
        )
        with mock.patch.object(rn_doctor, "node", return_value=None):
            [missing] = rn_doctor.run(self.root)
        self.assertFalse(missing.ok)
        with (
            mock.patch.object(rn_doctor, "node", return_value="node"),
            mock.patch.object(rn_doctor.proc, "run", return_value=result("v20.11.0\n")),
        ):
            text = "\n".join(line.render() for line in project_checks(self.root))
        self.assertIn("Node 20.11.0", text)

    def test_scan_and_setup(self) -> None:
        text = scan(self.root, {})
        self.assertIn("## React Native", text)
        self.assertIn("- React Native CLI, react-native 0.82.1, packages with npm", text)
        self.assertIn("- Native code: Android (android/), iOS (ios/)", text)
        self.assertIn("- Checks: TypeScript (tsc --noEmit), ESLint, Prettier, Jest", text)
        self.assertIn("- Libraries: React Navigation, Zustand", text)
        self.assertIn("- Translations with i18next: JSON files in src/locales (ar, en)", text)
        self.assertIn("- Tests: 1 test file", text)
        said: list[str] = []
        asked: list[str] = []

        def ask(question: str) -> str:
            asked.append(question)
            return ""

        home = str(self.tmp / "user")
        with (
            mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home}),
            mock.patch.object(rn_project, "node", return_value="node"),
        ):
            cfg = setup_project(Prompter(ask=ask, say=said.append), self.root)
        self.assertEqual(cfg["project"]["platforms"], ["react-native"])
        self.assertEqual(cfg["locales"]["supported"], ["en", "ar"])
        self.assertTrue(
            any(line.startswith("React Native checks use the project's own") for line in said)
        )
        self.assertTrue(any("ESLint (on the lines a change adds)" in q for q in asked))

    def test_expo_prebuild_in_the_understanding(self) -> None:
        package = {**PACKAGE, "dependencies": {"expo": "~54.0.0", "react-native": "0.81.4"}}
        write(
            self.root,
            {"package.json": json.dumps(package), ".gitignore": "node_modules/\nandroid/\nios/\n"},
        )
        text = scan(self.root, {})
        self.assertIn("generated by `npx expo prebuild`", text)
        self.assertIn("prefer `npx expo install <name>`", text)


class FlowTests(flow_tests.FlowTestCase):
    project_cfg = {"project": {"platforms": ["react-native"]}}

    def test_the_react_native_checks_run_in_the_pipeline(self) -> None:
        write(
            self.root,
            {
                "package.json": json.dumps(PACKAGE),
                "locales/en.json": json.dumps({"title": "Shop"}),
                "locales/ar.json": json.dumps({"title": "متجر"}, ensure_ascii=False),
            },
        )
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "react native")
        seen: list[list[str]] = []

        def fake_check(root: Path, ctx: Any, cfg: dict[str, Any], **_: Any) -> CheckResult:
            seen.append([c.path for c in ctx.changes])
            return CheckResult("PASS", checks.RnPlan(typecheck=True), [], 1.0, unit="steps")

        self.start(Size.S)
        english = json.dumps({"title": "Shop", "pay": "Pay"})
        self.team.implementer.append(flow_tests.edit(("locales/en.json", english)))
        with mock.patch.object(flow.rn_checks, "check", side_effect=fake_check):
            outcome = flow.run_pipeline(self.harness())
        self.assertTrue(outcome.ok, outcome.message)
        self.assertEqual(seen, [["locales/en.json"]])
        h = self.harness()
        task = h.store.require_active()
        self.assertEqual(task.latest_receipt("checks")["builds"], {"React Native": "PASS"})
        findings = h.load_json(task, "findings.json")
        self.assertIn(("i18n", "locales/ar.json"), [(f["detector"], f["file"]) for f in findings])
