"""iOS: the Xcode project reader, the checks plan, xcodebuild results, detectors, doctor."""

from __future__ import annotations

import json
import os
import plistlib
import sys
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest import mock

from mobile_harness import proc
from mobile_harness.core import snapshot
from mobile_harness.detectors import Severity, run_all
from mobile_harness.detectors.base import build_context
from mobile_harness.platforms.ios import checks, plist, simulator
from mobile_harness.platforms.ios import device as ios_device
from mobile_harness.platforms.ios import doctor as ios_doctor
from mobile_harness.platforms.ios.project import load
from mobile_harness.scan import scan
from mobile_harness.setup.prompts import Prompter
from mobile_harness.setup.wizard import setup_project

from .helpers import TempHomeTestCase, git, make_repo
from .ios_fixtures import (
    CLASSIC,
    HANG_REPORT,
    OBJC_CRASH,
    OTHER_APP_CRASH,
    SWIFT_CRASH,
    classic_shop,
    ips,
    synced_notes,
    write_files,
)

SIMULATORS = {
    "devices": {
        "com.apple.CoreSimulator.SimRuntime.iOS-18-4": [
            {"udid": "OLD-1", "name": "iPhone 16", "state": "Shutdown", "isAvailable": True}
        ],
        "com.apple.CoreSimulator.SimRuntime.iOS-26-0": [
            {"udid": "NEW-2", "name": "iPhone 17 Pro", "state": "Shutdown", "isAvailable": True},
            {"udid": "NEW-1", "name": "iPhone 17", "state": "Shutdown", "isAvailable": True},
            {"udid": "PAD-1", "name": "iPad Air 11-inch", "state": "Shutdown"},
            {"udid": "GONE", "name": "iPhone 15", "isAvailable": False},
        ],
        "com.apple.CoreSimulator.SimRuntime.watchOS-12-0": [
            {"udid": "W-1", "name": "Apple Watch", "state": "Shutdown"}
        ],
    }
}


def result(stdout: str = "", code: int = 0, stderr: str = "") -> proc.Result:
    return proc.Result([], code, stdout, stderr, 0.1)


class PlistTests(unittest.TestCase):
    def test_values_and_escapes(self) -> None:
        data = plist.parse(
            '{ a = 1; b = "x \\"y\\" \\U00e9"; c = (one, "two words", ); d = {}; e = <0aff>; '
            "f = Sources/App; /* note */ g = x // end\n; }"
        )
        self.assertEqual(data["b"], 'x "y" é')
        self.assertEqual(data["c"], ["one", "two words"])
        self.assertEqual(data["e"], b"\n\xff")
        self.assertEqual(data["f"], "Sources/App")
        self.assertEqual(data["g"], "x")

    def test_errors_name_the_line(self) -> None:
        for broken, words in (
            ("{\n a = b;\n", "line 3: unclosed '{'"),
            ("{ a = (b c); }", "expected ',' or ')'"),
            ('{ a = "b; }', "unclosed quote"),
            ("{ a = b; }}", "unexpected text after the end"),
            ("{ a = b /* no end ; }", "expected ';'"),
        ):
            with self.assertRaises(plist.ParseError) as caught:
                plist.parse(broken)
            self.assertIn(words, str(caught.exception))


class ProjectTests(TempHomeTestCase):
    def test_classic_groups(self) -> None:
        project = load(classic_shop(self.tmp / "shop"))
        assert project is not None
        self.assertEqual(project.container, "Shop.xcodeproj")
        self.assertFalse(project.synced)
        self.assertEqual(sorted(project.targets), ["Shop", "ShopTests", "ShopUITests"])
        shop = project.targets["Shop"]
        self.assertTrue(shop.is_app)
        self.assertIn("Shop/en.lproj/Localizable.strings", shop.files)
        self.assertEqual(shop.packages, {"Core"})
        self.assertEqual(shop.settings["IPHONEOS_DEPLOYMENT_TARGET"], "16.0")
        self.assertEqual(shop.settings["PRODUCT_NAME"], "Shop")
        self.assertEqual(project.targets["ShopTests"].depends_on, {"Shop"})
        self.assertEqual(project.targets["ShopUITests"].depends_on, {"Shop"})
        self.assertEqual(project.owners("Shop/Cart/CartView.swift"), {"Shop"})
        self.assertEqual(project.owners("Shop/Assets.xcassets/AppIcon.appiconset/a.json"), {"Shop"})
        self.assertEqual(project.owners("Shop/New.swift"), set(), "not in any target yet")
        self.assertEqual(project.owners("Packages/Core/Sources/Core/Money.swift"), {"Shop"})
        self.assertEqual(project.dependents({"Shop"}), {"ShopTests", "ShopUITests"})
        scheme = project.scheme()
        assert scheme is not None
        self.assertEqual(scheme.tests, ["ShopTests", "ShopUITests", "CoreTests"])
        self.assertEqual(scheme.launch, "Shop")
        self.assertEqual(
            [(p.dir, p.products, p.tests) for p in project.packages],
            [("Packages/Core", ["Core"], ["CoreTests"])],
        )

    def test_synchronized_folders_and_exceptions(self) -> None:
        project = load(synced_notes(self.tmp / "notes"))
        assert project is not None
        self.assertTrue(project.synced)
        self.assertEqual(project.owners("Notes/New.swift"), {"Notes"})
        self.assertEqual(project.owners("Notes/Info.plist"), set())
        self.assertEqual(project.owners("Notes/Preview/Sample.swift"), set())
        self.assertEqual(project.owners("Notes/Shared/Note.swift"), {"Notes", "NotesWidget"})
        self.assertEqual(project.targets["NotesTests"].depends_on, {"Notes"})
        self.assertEqual(project.schemes, [])
        self.assertEqual(project.scheme_names(), ["Notes"])

    def test_a_broken_project_file_is_reported(self) -> None:
        root = classic_shop(self.tmp / "shop")
        (root / "Shop.xcodeproj/project.pbxproj").write_text(CLASSIC[:-40], encoding="utf-8")
        project = load(root)
        assert project is not None
        self.assertEqual(project.targets, {})
        self.assertIn("could not be read", project.problems[0])
        for text in ("embedAndSign\n", "(a, b)\n", "{objects = (1, 2);}\n"):
            (root / "Shop.xcodeproj/project.pbxproj").write_text(text, encoding="utf-8")
            project = load(root)
            assert project is not None
            self.assertEqual(project.targets, {}, text)
            self.assertIn("could not be read: it is not an Xcode project", project.problems[0])

    def test_generators_and_packages_alone(self) -> None:
        root = write_files(
            self.tmp / "kit",
            {
                "Package.swift": 'let package = Package(name: "Kit", products: [], targets: [\n'
                '.target(name: "Kit"), .testTarget(name: "KitTests")])\n',
                "Sources/Kit/A.swift": "",
            },
        )
        project = load(root)
        assert project is not None
        self.assertEqual(project.container, "")
        plan = checks.plan_checks(project, ["Sources/Kit/A.swift"])
        self.assertEqual((plan.scheme, plan.tests), ("Kit", ["KitTests"]))
        (root / "project.yml").write_text("name: Kit\n", encoding="utf-8")
        self.assertEqual(load(root).generator, "xcodegen")  # type: ignore[union-attr]
        self.assertIsNone(load(make_repo(self.tmp / "empty")))


class PlanTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = classic_shop(self.tmp / "shop")
        project = load(self.root)
        assert project is not None
        self.project = project

    def plan(self, *changed: str, **kw: Any) -> checks.IosPlan:
        return checks.plan_checks(self.project, list(changed), **kw)

    def test_only_the_tests_a_change_can_affect(self) -> None:
        plan = self.plan("Shop/Cart/CartView.swift")
        self.assertTrue(plan.build)
        self.assertEqual(plan.tests, ["ShopTests"], "UI tests run only when they change")
        self.assertEqual(plan.why["ShopTests"], "depends on a changed target")
        self.assertEqual(self.plan("ShopUITests/ShopUITests.swift").tests, ["ShopUITests"])
        self.assertEqual(
            self.plan("Packages/Core/Sources/Core/Money.swift").tests, ["ShopTests", "CoreTests"]
        )
        setup = self.plan("Shop.xcodeproj/project.pbxproj")
        self.assertEqual(setup.tests, ["ShopTests", "ShopUITests", "CoreTests"])
        self.assertEqual(self.plan("README.md").tasks, [])
        self.assertEqual(self.plan("Shop/Cart/CartView.swift", tests=False).tests, [])

    def test_swiftlint_and_the_command(self) -> None:
        self.assertEqual(self.plan("Shop/Cart/CartView.swift").lint, [])
        (self.root / ".swiftlint.yml").write_text("disabled_rules: []\n", encoding="utf-8")
        plan = self.plan("Shop/Cart/CartView.swift", "Shop/Gone.swift")
        self.assertEqual(plan.lint, ["Shop/Cart/CartView.swift"], "deleted files are not linted")
        self.assertEqual(
            plan.tasks,
            ["SwiftLint on 1 file(s)", "xcodebuild test -scheme Shop", "test ShopTests"],
        )
        argv = checks.xcodebuild_argv(plan, "platform=iOS Simulator,id=X", Path("/s"))
        self.assertEqual(argv[:5], ["xcodebuild", "-project", "Shop.xcodeproj", "-scheme", "Shop"])
        self.assertIn("-only-testing:ShopTests", argv)
        self.assertEqual(argv[-1], "test")
        plan.tests = []
        plan.container = "Shop.xcworkspace"
        argv = checks.xcodebuild_argv(plan, "platform=iOS Simulator,id=X", Path("/s"))
        self.assertEqual((argv[1], argv[-1]), ("-workspace", "build"))


class SimulatorTests(unittest.TestCase):
    def test_choose(self) -> None:
        sims = simulator.parse(json.dumps(SIMULATORS))
        self.assertEqual(len(sims), 4, "unavailable devices and other platforms are left out")
        self.assertEqual(simulator.choose(sims).udid, "NEW-1")  # type: ignore[union-attr]
        self.assertEqual(simulator.choose(sims, "iPhone 16").runtime, "iOS 18.4")  # type: ignore[union-attr]
        self.assertIsNone(simulator.choose(sims, "iPhone 3G"))
        sims[0].state = "Booted"
        self.assertEqual(simulator.choose(sims).udid, "OLD-1", "a booted iPhone is used first")  # type: ignore[union-attr]
        self.assertEqual(simulator.parse("not json"), [])


BUILD_ERRORS = {
    "status": "failed",
    "errorCount": 2,
    "errors": [
        {
            "issueType": "Swift Compiler Error",
            "message": "Cannot find 'total' in scope",
            "targetName": "Shop",
            "sourceURL": "file://{root}/Shop/Cart/CartView.swift#StartingLineNumber=11&StartingColumnNumber=4",
        },
        {"issueType": "Error", "message": "Linker command failed with exit code 1"},
    ],
    "warnings": [{"issueType": "Warning", "message": "unused variable"}],
}
TEST_RESULTS = {
    "testNodes": [
        {
            "nodeType": "Test Plan",
            "name": "Shop",
            "result": "Failed",
            "children": [
                {
                    "nodeType": "Unit test bundle",
                    "name": "ShopTests",
                    "result": "Failed",
                    "children": [
                        {
                            "nodeType": "Test Suite",
                            "name": "CartTests",
                            "result": "Failed",
                            "children": [
                                {
                                    "nodeType": "Test Case",
                                    "name": "testTotal()",
                                    "result": "Failed",
                                    "children": [
                                        {
                                            "nodeType": "Failure Message",
                                            "name": "CartTests.swift:14: XCTAssertEqual failed: "
                                            '("3") is not equal to ("4")',
                                        }
                                    ],
                                },
                                {
                                    "nodeType": "Test Case",
                                    "name": "testEmpty()",
                                    "result": "Failed",
                                },
                                {"nodeType": "Test Case", "name": "testOk()", "result": "Passed"},
                            ],
                        }
                    ],
                }
            ],
        }
    ]
}


class FakeXcode:
    """Answers xcrun and xcodebuild like a Mac would, from a script."""

    def __init__(
        self,
        root: Path,
        *,
        code: int = 0,
        log: str = "",
        bundle: bool = True,
        build: dict | None = None,
        tests: dict | None = None,
        xcresult_ok: bool = True,
        lint: str | None = None,
    ) -> None:
        self.root = root
        self.code = code
        self.log = log
        self.bundle = bundle
        self.build = build or {"status": "succeeded", "errors": []}
        self.tests = tests
        self.xcresult_ok = xcresult_ok
        self.lint = lint
        self.calls: list[list[str]] = []
        self.timed_out = False

    def __call__(self, argv: list[str], **_: Any) -> proc.Result:
        self.calls.append(argv)
        if argv[:2] == ["xcrun", "simctl"]:
            return result(json.dumps(SIMULATORS))
        if argv[:2] == ["xcrun", "xcresulttool"]:
            if not self.xcresult_ok:
                return result("", 64, "Error: unknown subcommand")
            data = self.build if argv[3] == "build-results" else self.tests
            if data is None:
                return result("", 1, "no tests")
            text = json.dumps(data).replace("{root}", self.root.resolve().as_posix())
            return result(text)
        if argv[0] == "xcodebuild":
            if self.bundle:
                Path(argv[argv.index("-resultBundlePath") + 1]).mkdir(parents=True)
            if self.timed_out:
                return proc.Result(argv, -1, self.log, "", 1.0, timed_out=True)
            return result(self.log, self.code)
        if argv[0].endswith("swiftlint"):
            return result(self.lint or "[]", 2 if self.lint else 0)
        raise AssertionError(f"unexpected command {argv}")


@unittest.skipIf(sys.platform == "win32", "xcodebuild prints POSIX paths")
class RunTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = classic_shop(make_repo(self.tmp / "shop")).resolve()
        project = load(self.root)
        assert project is not None
        self.project = project
        patcher = mock.patch.object(simulator, "on_mac", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_with(self, fake: FakeXcode, *changed: str, cfg: dict | None = None) -> Any:
        settings = cfg or {"checks": {"definition_of_done": ["compile", "impacted_tests", "lint"]}}
        with mock.patch.object(checks.proc, "run", side_effect=fake):
            return checks.check(
                self.root,
                list(changed or ["Shop/Cart/CartView.swift"]),
                settings,
                timeout_s=60,
                wait_for_lock_s=5,
            )

    def test_compile_errors_come_from_the_result_bundle(self) -> None:
        fake = FakeXcode(self.root, code=65, build=BUILD_ERRORS)
        outcome = self.run_with(fake)
        self.assertEqual(outcome.status, "FAIL")
        self.assertEqual(
            [p.short() for p in outcome.problems],
            [
                "[compile] Shop/Cart/CartView.swift:12 Cannot find 'total' in scope",
                "[compile] Linker command failed with exit code 1",
            ],
        )
        build = next(c for c in fake.calls if c[0] == "xcodebuild")
        self.assertIn("platform=iOS Simulator,id=NEW-1", build)
        self.assertIn("-only-testing:ShopTests", build)
        self.assertIn("Note: Simulator: iPhone 17 (iOS 26.0).", outcome.summary())

    def test_failed_tests_come_with_their_file(self) -> None:
        outcome = self.run_with(FakeXcode(self.root, code=65, tests=TEST_RESULTS))
        self.assertEqual(
            [p.short() for p in outcome.problems],
            [
                "[test] ShopTests/CartTests.swift:14 CartTests.testTotal() failed: "
                'XCTAssertEqual failed: ("3") is not equal to ("4")',
                "[test] CartTests.testEmpty() failed",
            ],
        )

    def test_a_passing_run(self) -> None:
        outcome = self.run_with(FakeXcode(self.root, tests={"testNodes": []}))
        self.assertEqual(outcome.status, "PASS", outcome.summary())
        self.assertIn("All checks passed (2 steps)", outcome.summary())

    def test_the_machine_not_the_code(self) -> None:
        log = (
            "xcodebuild: error: Unable to find a destination matching the provided "
            "destination specifier:\n\t\t{ platform:iOS Simulator, id:NEW-1 }"
        )
        outcome = self.run_with(FakeXcode(self.root, code=70, log=log, bundle=False))
        self.assertEqual(outcome.status, "ENVIRONMENT")
        fake = FakeXcode(self.root, code=65)
        fake.timed_out = True
        self.assertEqual(self.run_with(fake).status, "ENVIRONMENT")
        with mock.patch.object(simulator, "choose", return_value=None):
            missing = self.run_with(FakeXcode(self.root))
        self.assertEqual(missing.status, "ENVIRONMENT")
        self.assertIn("No iOS simulator is available", missing.problems[0].message)

    def test_the_log_is_read_without_a_result_bundle(self) -> None:
        log = "\n".join(
            [
                f"{self.root}/Shop/Cart/CartView.swift:3:9: error: missing return in closure",
                f"{self.root}/ShopTests/CartTests.swift:20: error: -[ShopTests.CartTests "
                "testTotal] : XCTAssertTrue failed",
                "✘ Test total() recorded an issue at CartTests.swift:31:5: "
                "Expectation failed: 1 == 2",
                "** TEST FAILED **",
            ]
        )
        outcome = self.run_with(FakeXcode(self.root, code=65, log=log, xcresult_ok=False))
        self.assertEqual(
            [p.short() for p in outcome.problems],
            [
                "[compile] Shop/Cart/CartView.swift:3 missing return in closure",
                "[test] ShopTests/CartTests.swift:20 ShopTests.CartTests.testTotal failed: "
                "XCTAssertTrue failed",
                "[test] ShopTests/CartTests.swift:31 total() failed: Expectation failed: 1 == 2",
            ],
        )

    def test_swiftlint_errors_in_the_changed_files(self) -> None:
        (self.root / ".swiftlint.yml").write_text("{}\n", encoding="utf-8")
        lint = json.dumps(
            [
                {
                    "file": f"{self.root}/Shop/Cart/CartView.swift",
                    "line": 4,
                    "severity": "Error",
                    "reason": "Force casts should be avoided",
                    "rule_id": "force_cast",
                },
                {
                    "file": f"{self.root}/Shop/Cart/CartView.swift",
                    "line": 9,
                    "severity": "Warning",
                    "reason": "Line too long",
                    "rule_id": "line_length",
                },
            ]
        )
        with mock.patch.object(checks.shutil, "which", return_value="/usr/bin/swiftlint"):
            outcome = self.run_with(FakeXcode(self.root, lint=lint))
        self.assertEqual(
            [p.short() for p in outcome.problems],
            ["[lint] Shop/Cart/CartView.swift:4 Force casts should be avoided (force_cast)"],
        )
        with mock.patch.object(checks.shutil, "which", return_value=None):
            outcome = self.run_with(FakeXcode(self.root))
        self.assertIn("SwiftLint is configured but not installed", outcome.notes[0])

    def test_off_a_mac_the_checks_are_skipped_and_say_so(self) -> None:
        with mock.patch.object(simulator, "on_mac", return_value=False):
            outcome = self.run_with(FakeXcode(self.root))
        self.assertEqual(outcome.status, "SKIPPED")
        self.assertEqual(outcome.notes, [checks.OFF_MAC])

    def test_a_generated_project_is_generated_first(self) -> None:
        (self.root / "project.yml").write_text("name: Shop\n", encoding="utf-8")
        with mock.patch.object(checks.shutil, "which", return_value=None):
            missing = self.run_with(FakeXcode(self.root))
        self.assertEqual(missing.status, "ENVIRONMENT")
        self.assertIn("install it (brew install xcodegen)", missing.problems[0].message)
        fake = FakeXcode(self.root)
        original = fake.__call__

        def with_xcodegen(argv: list[str], **kw: Any) -> proc.Result:
            if argv[0].endswith("xcodegen"):
                fake.calls.append(argv)
                return result("Spec validation error: target Shop has no sources", 1)
            return original(argv, **kw)

        with (
            mock.patch.object(checks.shutil, "which", return_value="/usr/local/bin/xcodegen"),
            mock.patch.object(checks.proc, "run", side_effect=with_xcodegen),
        ):
            failed = checks.check(
                self.root, ["Shop/Cart/CartView.swift"], {}, timeout_s=60, wait_for_lock_s=5
            )
        self.assertEqual(failed.status, "FAIL")
        self.assertIn("XcodeGen could not generate the project", failed.problems[0].message)


class DetectorTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = classic_shop(make_repo(self.tmp / "shop"))
        write_files(
            self.root,
            {
                "Shop/Localizable.xcstrings": json.dumps(
                    {
                        "sourceLanguage": "en",
                        "strings": {
                            "cart.empty": {
                                "localizations": {
                                    "en": {"stringUnit": {"state": "translated", "value": "Empty"}},
                                    "ar": {"stringUnit": {"state": "translated", "value": "فارغة"}},
                                }
                            }
                        },
                        "version": "1.0",
                    },
                    indent=2,
                ),
            },
        )
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "init")
        self.base = snapshot.write_tree(self.root)

    def context(self) -> Any:
        return build_context(self.root, self.base, snapshot.write_tree(self.root))

    def test_new_strings_need_every_translation(self) -> None:
        catalog = json.loads((self.root / "Shop/Localizable.xcstrings").read_text(encoding="utf-8"))
        catalog["strings"]["cart.checkout"] = {"localizations": {"en": {"stringUnit": {}}}}
        catalog["strings"]["debug.id"] = {"shouldTranslate": False}
        (self.root / "Shop/Localizable.xcstrings").write_text(json.dumps(catalog), encoding="utf-8")
        (self.root / "Shop/en.lproj/Localizable.strings").write_text(
            '"cart.title" = "Cart";\n"cart.pay" = "Pay";\n', encoding="utf-8"
        )
        found = checks.strings_parity(self.context())
        self.assertEqual(
            [(f.file, f.message) for f in found],
            [
                (
                    "Shop/Localizable.xcstrings",
                    "New strings without a ar translation: cart.checkout.",
                ),
                ("Shop/ar.lproj/Localizable.strings", "Missing translations: cart.pay."),
            ],
        )

    def test_the_project_file(self) -> None:
        pbxproj = self.root / "Shop.xcodeproj/project.pbxproj"
        pbxproj.write_text(
            CLASSIC.replace("SWIFT_VERSION = 5.0", "SWIFT_VERSION = 6.0"), encoding="utf-8"
        )
        found = checks.project_file(self.context())
        self.assertEqual([f.severity for f in found], [Severity.WARNING])
        pbxproj.write_text(
            CLASSIC.replace("\t};\n\trootObject", "<<<<<<< HEAD\n\t};\n\trootObject"),
            encoding="utf-8",
        )
        found = checks.project_file(self.context())
        self.assertEqual([f.severity for f in found], [Severity.CRITICAL])
        self.assertIn("merge conflict markers", found[0].message)
        pbxproj.write_text(
            CLASSIC.replace("isa = PBXGroup;", "isa = PBXGroup", 1), encoding="utf-8"
        )
        self.assertIn("no longer parses", checks.project_file(self.context())[0].message)

    def test_a_new_file_no_target_builds(self) -> None:
        (self.root / "Shop/Cart/CartRow.swift").write_text("struct CartRow {}\n", encoding="utf-8")
        (self.root / "Packages/Core/Sources/Core/Tax.swift").write_text("", encoding="utf-8")
        (self.root / "Scripts/tool.swift").parent.mkdir()
        (self.root / "Scripts/tool.swift").write_text("", encoding="utf-8")
        found = checks.target_membership(self.context(), load(self.root))
        self.assertEqual(
            [(f.file, f.severity) for f in found], [("Shop/Cart/CartRow.swift", Severity.CRITICAL)]
        )
        self.assertIn("the files next to it are in Shop", found[0].message)
        synced = synced_notes(make_repo(self.tmp / "notes"))
        git(synced, "add", "-A")
        git(synced, "commit", "-q", "-m", "init")
        base = snapshot.write_tree(synced)
        (synced / "Notes/NewNote.swift").write_text("", encoding="utf-8")
        ctx = build_context(synced, base, snapshot.write_tree(synced))
        self.assertEqual(checks.target_membership(ctx, load(synced)), [])

    def test_code_store_and_snapshot_detectors(self) -> None:
        (self.root / "Shop/Cart/CartView.swift").write_text(
            "import SwiftUI\nstruct CartView: View {\n"
            '    var body: some View { Text("Your cart") }\n'
            '    func setUp() { label.text = "Total price"; view.leftAnchor.constraint(x) }\n}\n',
            encoding="utf-8",
        )
        (self.root / "Shop.xcodeproj/project.pbxproj").write_text(
            CLASSIC.replace(
                "IPHONEOS_DEPLOYMENT_TARGET = 16.0", "IPHONEOS_DEPLOYMENT_TARGET = 17.0"
            ),
            encoding="utf-8",
        )
        (self.root / "ShopTests/CartTests.swift").write_text(
            "import XCTest\nfinal class CartTests: XCTestCase {\n"
            "    func testCard() { assertSnapshot(of: view, as: .image, record: true) }\n}\n",
            encoding="utf-8",
        )
        head = snapshot.write_tree(self.root)
        found = [(f.detector, f.line, f.message) for f in run_all(self.root, self.base, head)]
        text = "\n".join(str(f) for f in found)
        self.assertIn("('i18n', 4, 'Hardcoded user-facing text", text)
        self.assertNotIn("('i18n', 3,", text, "SwiftUI Text is localized by itself")
        self.assertIn("('rtl', 4,", text)
        self.assertIn("The minimum iOS version changed from 16.0 to 17.0.", text)
        self.assertIn("Snapshot tests were set to record new reference images.", text)


class DoctorScanSetupTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = classic_shop(make_repo(self.tmp / "shop"))

    def test_doctor(self) -> None:
        with mock.patch.object(simulator, "on_mac", return_value=False):
            self.assertIn("need a Mac", ios_doctor.run(self.root)[0].detail)

        def mac(argv: list[str], **_: Any) -> proc.Result:
            if argv[0] == "xcodebuild":
                return result("Xcode 26.1\nBuild version 17B55\n")
            return result(json.dumps(SIMULATORS))

        with (
            mock.patch.object(simulator, "on_mac", return_value=True),
            mock.patch.object(ios_doctor.proc, "run", side_effect=mac),
        ):
            lines = {c.name: c for c in ios_doctor.run(self.root, {"ios": {"scheme": "Nope"}})}
        self.assertEqual(lines["Xcode"].detail, "Xcode 26.1")
        self.assertEqual(lines["simulator"].detail, "checks use iPhone 17 (iOS 26.0)")
        self.assertFalse(lines["scheme"].ok)
        self.assertIn("Convert to Folder", lines["Xcode groups"].fix)

    def test_scan_and_setup(self) -> None:
        text = scan(self.root, {})
        self.assertIn("## iOS", text)
        self.assertIn("- Targets: Shop (app), ShopTests (unit tests), ShopUITests (UI tests)", text)
        self.assertIn("classic groups", text)
        self.assertIn("- Scheme Shop (tests: ShopTests, ShopUITests, CoreTests)", text)
        self.assertIn("- Minimum iOS: 16.0", text)
        self.assertIn("- Translations: ar, en", text)
        said: list[str] = []
        home = str(self.tmp / "user")
        with (
            mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home}),
            mock.patch.object(simulator, "on_mac", return_value=False),
        ):
            cfg = setup_project(Prompter(ask=lambda _q: "", say=said.append), self.root)
        self.assertEqual(cfg["ios"]["scheme"], "Shop")
        self.assertIn("iOS checks need a Mac with Xcode; on this computer they are skipped.", said)
        self.assertTrue(any(line.startswith("Project file: classic groups") for line in said))


SWIFT_TITLE = (
    "Shop/CartModel.swift:42: Fatal error: Unexpectedly found nil while unwrapping an "
    "Optional value"
)
SWIFT_AT = "CartModel.total.getter (CartModel.swift:42)"


class FakeSimulator:
    """Answers xcodebuild and simctl from a script, and records them."""

    def __init__(self, reports: Path, crash: str = "", build_ok: bool = True) -> None:
        self.reports = reports
        self.crash = crash
        self.build_ok = build_ok
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str], **_: Any) -> proc.Result:
        self.calls.append(argv)
        if argv[0] == "xcodebuild":
            if not self.build_ok:
                return result("", 65, "error: Signing for Shop requires a development team")
            derived = Path(argv[argv.index("-derivedDataPath") + 1])
            app = derived / "Build/Products/Debug-iphonesimulator/Shop.app"
            app.mkdir(parents=True, exist_ok=True)
            info = {"CFBundleIdentifier": "com.shop.app", "CFBundleExecutable": "Shop"}
            with (app / "Info.plist").open("wb") as handle:
                plistlib.dump(info, handle, fmt=plistlib.FMT_BINARY)
            return result("** BUILD SUCCEEDED **")
        command = argv[2:3]
        if command == ["list"]:
            return result(json.dumps(SIMULATORS))
        if command == ["launch"]:
            if self.crash:
                now = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S.0000 %z")
                text = self.crash.replace("2026-12-12 13:01:04.8812 +0200", now)
                self.reports.mkdir(parents=True, exist_ok=True)
                (self.reports / "Shop-2026-12-12-130105.ips").write_text(text, "utf-8")
            return result(f"{argv[-1]}: 4242\n")
        return result()


class DeviceTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = classic_shop(make_repo(self.tmp / "shop"))
        self.reports = self.tmp / "DiagnosticReports"
        self.reports.mkdir()
        self.cfg: dict[str, Any] = {"device": {"smoke_seconds": 0}}
        self.plan = checks.IosPlan(scheme="Shop", container="Shop.xcodeproj", build=True)

    def test_crash_reports(self) -> None:
        header, body = ios_device.parse_report(SWIFT_CRASH) or ({}, {})
        crash = ios_device.crash_from_report(header, body, "com.shop.app", "Shop")
        assert crash is not None
        self.assertEqual(crash.short(), f"{SWIFT_TITLE} at {SWIFT_AT}")
        self.assertEqual(crash.lines[:2], ["Process: Shop", "Exception: EXC_BREAKPOINT (SIGTRAP)"])
        self.assertIn("1 Shop.debug.dylib CartModel.total.getter (CartModel.swift:42)", crash.lines)
        self.assertEqual(ios_device.report_time(header, body), 1797073264.0)
        widget = ios_device.crash_from_report(
            *(ios_device.parse_report(OBJC_CRASH) or ({}, {})), "com.shop.app", "Shop"
        )
        assert widget is not None, "an extension of the app is the app"
        self.assertEqual(widget.process, "ShopWidget")
        self.assertTrue(widget.exception.startswith("*** Terminating app due to uncaught"))
        self.assertEqual(widget.at, "Shop.debug.dylib + 20", "the thrower, not the abort")
        for text in (OTHER_APP_CRASH, HANG_REPORT):
            parsed = ios_device.parse_report(text)
            assert parsed is not None
            self.assertIsNone(ios_device.crash_from_report(*parsed, "com.shop.app", "Shop"))
        self.assertIsNone(ios_device.parse_report("not json"))
        by_name = ips(
            {"bug_type": "309"}, {"procName": "Shop", "exception": {"type": "EXC_BAD_ACCESS"}}
        )
        found = ios_device.crash_from_report(
            *(ios_device.parse_report(by_name) or ({}, {})), "", "Shop"
        )
        assert found is not None
        self.assertEqual(found.short(), "EXC_BAD_ACCESS")

    def test_reports_since_a_time(self) -> None:
        since = 1797073000.0  # 2026-12-12 12:56:40 +0200
        files = {
            "Shop-new.ips": SWIFT_CRASH,
            "Shop-old.ips": SWIFT_CRASH.replace(
                "2026-12-12 13:01:04.8812", "2026-12-01 09:00:00.0"
            ),
            "Other.ips": OTHER_APP_CRASH,
            "Broken.ips": "{",
            "Shop.diag": SWIFT_CRASH,
        }
        for name, text in files.items():
            (self.reports / name).write_text(text, encoding="utf-8")
        os.utime(self.reports / "Shop-old.ips", (since + 5, since + 5))  # copied later
        os.utime(self.reports / "Shop-new.ips", (since + 5, since + 5))
        found = ios_device.mac_crashes(since, "com.shop.app", "Shop", self.reports)
        self.assertEqual([c.short() for c in found], [f"{SWIFT_TITLE} at {SWIFT_AT}"])
        self.assertEqual(
            ios_device.mac_crashes(since, "com.shop.app", "Shop", self.tmp / "none"), []
        )

    def test_the_app_of_a_scheme_and_its_build(self) -> None:
        project = load(self.root)
        assert project is not None
        target = ios_device.app_target(project, "Shop")
        assert target is not None
        self.assertEqual(target.name, "Shop")
        self.assertIs(ios_device.app_target(project, ""), target)
        folder = checks.state_dir(self.root)
        self.assertIsNone(ios_device.built_app(folder, target))
        FakeSimulator(self.reports)(["xcodebuild", "-derivedDataPath", str(folder / "DerivedData")])
        app = ios_device.built_app(folder, target)
        assert app is not None
        self.assertEqual((app.bundle_id, app.executable), ("com.shop.app", "Shop"))

    def smoke(self, fake: FakeSimulator, alive: bool = True, mac: bool = True) -> Any:
        with (
            mock.patch.object(simulator, "on_mac", return_value=mac),
            mock.patch.object(ios_device.proc, "run", side_effect=fake),
            mock.patch.object(ios_device, "reports_dir", return_value=self.reports),
            mock.patch.object(ios_device, "pid_alive", return_value=alive),
            mock.patch.object(ios_device.time, "sleep"),
        ):
            return ios_device.smoke_launch(self.root, self.plan, self.cfg, timeout_s=60)

    def test_smoke_launch(self) -> None:
        fake = FakeSimulator(self.reports)
        ok = self.smoke(fake)
        self.assertEqual(ok.status, "PASS", ok.message)
        self.assertEqual(
            ok.message, "The app opened on iPhone 17 (iOS 26.0) and ran 0 s without a crash."
        )
        build = fake.calls[1]
        self.assertEqual(build[-1], "build")
        self.assertNotIn("-resultBundlePath", build, "the checks' result bundle is kept")
        self.assertIn("platform=iOS Simulator,id=NEW-1", build)
        simctl = [call[2:4] for call in fake.calls if call[:2] == ["xcrun", "simctl"]]
        self.assertEqual(
            simctl,
            [
                ["list", "devices"],
                ["bootstatus", "NEW-1"],
                ["install", "NEW-1"],
                ["terminate", "NEW-1"],
                ["launch", "NEW-1"],
            ],
        )
        self.assertEqual(fake.calls[-1][-1], "com.shop.app")
        crashed = self.smoke(FakeSimulator(self.reports, crash=SWIFT_CRASH), alive=False)
        self.assertEqual(crashed.status, "FAIL")
        self.assertEqual(
            crashed.message,
            f"The app crashed on launch on iPhone 17 (iOS 26.0): {SWIFT_TITLE} at {SWIFT_AT}",
        )
        for report in self.reports.glob("*.ips"):
            report.unlink()
        gone = self.smoke(FakeSimulator(self.reports), alive=False)
        self.assertEqual(gone.status, "PASS")
        self.assertIn("It was not running at the end", gone.message)

    def test_smoke_launch_skips(self) -> None:
        failed = self.smoke(FakeSimulator(self.reports, build_ok=False))
        self.assertEqual(
            failed.message,
            "Smoke launch skipped: building the app failed "
            "(error: Signing for Shop requires a development team).",
        )
        off = self.smoke(FakeSimulator(self.reports), mac=False)
        self.assertEqual(off.message, "Smoke launch skipped: iOS needs a Mac.")
        self.plan = checks.IosPlan(scheme="", container="", build=True)
        self.assertIn("no app to open", self.smoke(FakeSimulator(self.reports)).message)
        self.plan = checks.IosPlan(scheme="Shop", container="Shop.xcodeproj", build=True)
        held = ios_device.LockBusy(self.tmp / "build.lock", {"purpose": "another build"})
        with mock.patch.object(ios_device, "file_lock", side_effect=held):
            busy = self.smoke(FakeSimulator(self.reports))
        self.assertEqual(busy.message, "Smoke launch skipped: the simulator or Xcode is busy.")

    def test_crash_capture(self) -> None:
        with mock.patch.object(simulator, "on_mac", return_value=False):
            self.assertIsNone(ios_device.capture_point(self.root, {}))
        with mock.patch.object(simulator, "on_mac", return_value=True):
            point = ios_device.capture_point(self.root, {"ios": {"scheme": "Shop"}})
        assert point is not None
        self.assertEqual((point["app_id"], point["process"]), ("com.shop.app", "Shop"))
        point["since"] = 1797073000.0
        (self.reports / "Shop.ips").write_text(SWIFT_CRASH, encoding="utf-8")
        os.utime(self.reports / "Shop.ips", (1797073265.0, 1797073265.0))
        with mock.patch.object(ios_device, "reports_dir", return_value=self.reports):
            self.assertEqual(len(ios_device.captured_crashes(point)), 1)

    def test_doctor_line(self) -> None:
        def mac(argv: list[str], **_: Any) -> proc.Result:
            if argv[0] == "xcodebuild":
                return result("Xcode 26.1\nBuild version 17B55\n")
            return result(json.dumps(SIMULATORS))

        cfg = {"device": {"smoke_launch": True, "crash_capture": False}}
        with (
            mock.patch.object(simulator, "on_mac", return_value=True),
            mock.patch.object(ios_doctor.proc, "run", side_effect=mac),
        ):
            lines = {c.name: c for c in ios_doctor.run(self.root, cfg)}
        self.assertEqual(
            lines["device (iOS)"].detail,
            "smoke launch on simulators (an iPhone's crashes are not read yet)",
        )
