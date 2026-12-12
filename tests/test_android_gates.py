"""The project's own style and screenshot tools, the smoke launch, and crash capture."""

from __future__ import annotations

import json
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from mobile_harness import proc
from mobile_harness.platforms.android import device, gates
from mobile_harness.platforms.android.checks import parse_output, plan_checks, run_checks
from mobile_harness.platforms.android.project import AndroidProject, load

from .helpers import TempHomeTestCase, make_repo

SETTINGS = 'include(":app", ":core:ui", ":feature:home")\n'
APP = """
plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.ktlint)
}
android { namespace = "com.shop"; defaultConfig { applicationId = "com.shop.app" } }
dependencies { implementation(project(":feature:home")) }
"""
UI = """
plugins { id("com.android.library"); kotlin("android"); id("io.github.takahirom.roborazzi") }
"""
HOME = """
plugins { id("com.android.library"); kotlin("android"); alias(libs.plugins.roborazzi) }
dependencies { implementation(project(":core:ui")) }
"""
ROOT = """
plugins {
    alias(libs.plugins.detekt) apply false
    id("com.diffplug.spotless") version "7.0.0"
}
"""
CONVENTION = 'class Lint : Plugin<Project> { fun apply() { pluginManager.apply("dev.detekt") } }'
CRASH_LOG = """\
1734000000.100  4242  4242 E AndroidRuntime: FATAL EXCEPTION: main
1734000000.100  4242  4242 E AndroidRuntime: Process: com.other, PID: 4242
1734000000.100  4242  4242 E AndroidRuntime: java.lang.IllegalStateException: not ours
1734000900.500  5151  5151 E AndroidRuntime: FATAL EXCEPTION: main
1734000900.500  5151  5151 E AndroidRuntime: Process: com.shop.app.debug, PID: 5151
1734000900.500  5151  5151 E AndroidRuntime: java.lang.NullPointerException: user was null
1734000900.500  5151  5151 E AndroidRuntime: \tat android.view.View.performClick(View.java:7448)
1734000900.500  5151  5151 E AndroidRuntime: \tat com.shop.home.HomeModel.load(HomeModel.kt:42)
1734000999.000  6000  6000 I ActivityManager: unrelated
"""


def shop(root: Path, *, convention: bool = False) -> AndroidProject:
    (root / "settings.gradle.kts").write_text(SETTINGS, encoding="utf-8")
    (root / "build.gradle.kts").write_text(ROOT, encoding="utf-8")
    for folder, text in (("app", APP), ("core/ui", UI), ("feature/home", HOME)):
        (root / folder).mkdir(parents=True, exist_ok=True)
        (root / folder / "build.gradle.kts").write_text(text, encoding="utf-8")
    if convention:
        plugin = root / "build-logic/convention/src/main/kotlin/Lint.kt"
        plugin.parent.mkdir(parents=True)
        plugin.write_text(CONVENTION, encoding="utf-8")
        stale = root / "build-logic/convention/build/generated/Stale.kt"
        stale.parent.mkdir(parents=True)
        stale.write_text('apply("org.jmailen.kotlinter")', encoding="utf-8")
    project = load(root)
    assert project is not None
    return project


class FindTests(TempHomeTestCase):
    def test_tools_per_module_from_the_root_and_from_conventions(self) -> None:
        project = shop(make_repo(self.tmp / "shop"), convention=True)
        found = gates.find(project)
        self.assertEqual(found.style, {"ktlint": [":app"], "detekt": [], "Spotless": []})
        self.assertEqual(found.screenshots, {"Roborazzi": [":core:ui", ":feature:home"]})
        self.assertNotIn("kotlinter", found.style, "build output folders are not read")
        lines = gates.describe(found)
        self.assertIn("Code style: ktlint, detekt, Spotless", lines[0])
        self.assertIn("never re-recorded", lines[1])

    def test_a_root_apply_false_only_declares(self) -> None:
        project = shop(make_repo(self.tmp / "shop"))
        self.assertNotIn("detekt", gates.find(project).style)

    def test_tasks(self) -> None:
        project = shop(make_repo(self.tmp / "shop"), convention=True)
        found = gates.find(project)
        self.assertEqual(
            gates.style_tasks(found, {":app", ":core:ui"}, code_changed=True),
            [":app:ktlintCheck", "detekt", "spotlessCheck"],
        )
        self.assertEqual(gates.style_tasks(found, {":app"}, code_changed=False), [])
        shots = gates.screenshot_tasks(project, found, {":feature:home", ":app"}, "debug")
        self.assertEqual(
            shots, {":feature:home:verifyRoborazziDebug": "feature/home/build/outputs/roborazzi"}
        )
        plan = plan_checks(project, ["core/ui/src/main/kotlin/Button.kt"], "debug")
        self.assertIn("detekt", plan.style)
        self.assertNotIn(":app:ktlintCheck", plan.style, "only the changed modules")
        quiet = plan_checks(project, ["core/ui/src/main/kotlin/Button.kt"], "debug", style=False)
        self.assertEqual(quiet.style, [])


class ParseTests(unittest.TestCase):
    def test_style_lines(self) -> None:
        root = Path(tempfile.gettempdir()).resolve() / "shop"
        base = root.as_posix()
        text = "\n".join(
            [
                f"{base}/app/src/main/kotlin/A.kt:3:1 Unexpected blank line(s) (standard:x)",
                f"{base}/app/src/main/kotlin/B.kt:10:5: Function is too long. [LongMethod]",
                f"Lint error > {base}/app/src/main/kotlin/C.kt:1:1 Wildcard import",
                "> Task :app:spotlessKotlinCheck FAILED",
                "The following files had format violations:",
                "    src/main/kotlin/D.kt",
                "        @@ -1 +1 @@",
                "Run './gradlew :app:spotlessApply' to fix these violations.",
            ]
        )
        problems = parse_output(text, root)
        self.assertEqual(
            [(p.kind, p.file, p.line) for p in problems],
            [
                ("style", "app/src/main/kotlin/A.kt", 3),
                ("style", "app/src/main/kotlin/B.kt", 10),
                ("style", "app/src/main/kotlin/C.kt", 1),
                ("style", "src/main/kotlin/D.kt", None),
            ],
        )


@unittest.skipIf(sys.platform == "win32", "uses a POSIX script as a fake gradlew")
class RunTests(TempHomeTestCase):
    def fake_gradlew(self, root: Path, outputs: dict[str, tuple[str, int]]) -> None:
        """Print the output of the first key found in the arguments."""
        script = root / "gradlew"
        script.write_text(
            f"#!{sys.executable}\nimport sys\nouts = {outputs!r}\n"
            "args = ' '.join(sys.argv[1:])\n"
            "for key, (text, code) in outs.items():\n"
            "    if key in args:\n"
            "        print(text)\n"
            "        sys.exit(code)\n"
            "print('BUILD SUCCESSFUL')\n",
            encoding="utf-8",
        )
        script.chmod(script.stat().st_mode | stat.S_IEXEC)

    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "shop").resolve()  # Gradle prints real paths
        self.project = shop(self.root, convention=True)
        self.changed = ["app/src/main/kotlin/A.kt"]
        self.plan = plan_checks(self.project, self.changed, "debug")

    def test_old_style_and_lint_problems_do_not_fail_a_change(self) -> None:
        old = (
            f"{self.root}/core/ui/src/main/kotlin/Old.kt:1:1 Wildcard import (standard:x)\n"
            f"{self.root}/app/src/main/res/values/old.xml:3: Error: Bad thing [X]\n"
            "> Task :core:ui:detekt FAILED\n> Task :app:lintDebug FAILED\nBUILD FAILED"
        )
        self.fake_gradlew(self.root, {"detekt": (old, 1)})
        result = run_checks(self.root, self.plan)
        self.assertEqual(result.status, "PASS", result.summary())
        self.assertIn(
            "2 lint and style problem(s) in files this change did not touch", result.notes[0]
        )
        self.assertIn("Not sent to the agents", result.summary())

    def test_style_problems_in_the_changed_files_fail(self) -> None:
        mine = (
            f"{self.root}/app/src/main/kotlin/A.kt:4:1 Needless blank line (standard:x)\n"
            "> Task :app:ktlintMainSourceSetCheck FAILED\nBUILD FAILED"
        )
        self.fake_gradlew(self.root, {"ktlint": (mine, 1)})
        result = run_checks(self.root, self.plan)
        self.assertEqual(result.status, "FAIL")
        self.assertEqual([p.kind for p in result.problems], ["style"])

    def test_style_output_from_a_passing_task_is_not_enforced(self) -> None:
        printed = f"{self.root}/app/src/main/kotlin/A.kt:4:1 Needless blank line (standard:x)"
        self.fake_gradlew(self.root, {"ktlint": (printed, 0)})
        self.assertEqual(run_checks(self.root, self.plan).status, "PASS")

    def test_a_compile_error_still_fails(self) -> None:
        broken = (
            f"e: file://{self.root}/app/src/main/kotlin/A.kt:2:5 Unresolved reference: x\n"
            f"{self.root}/core/ui/src/main/kotlin/Old.kt:1:1 Wildcard import (standard:x)\n"
            "> Task :app:compileDebugKotlin FAILED\n> Task :core:ui:detekt FAILED"
        )
        self.fake_gradlew(self.root, {"detekt": (broken, 1)})
        result = run_checks(self.root, self.plan)
        self.assertEqual(result.status, "FAIL")
        self.assertEqual([p.kind for p in result.problems], ["compile"])

    def test_an_unknown_style_task_is_dropped_and_the_checks_run_again(self) -> None:
        self.fake_gradlew(
            self.root, {"spotlessCheck": ("Task 'spotlessCheck' not found in root project", 1)}
        )
        result = run_checks(self.root, self.plan)
        self.assertEqual(result.status, "PASS", result.summary())
        self.assertEqual(
            result.notes, ["Skipped code-style tasks Gradle does not know: spotlessCheck."]
        )
        self.assertEqual(result.plan.style, [":app:ktlintCheck", "detekt"])

    def test_screenshots_are_shown_not_enforced(self) -> None:
        tasks = {":feature:home:verifyRoborazziDebug": "feature/home/build/outputs/roborazzi"}
        self.fake_gradlew(self.root, {})
        same = gates.verify_screenshots(self.root, tasks, timeout_s=60)
        self.assertEqual(same.status, "SAME")
        failed = "> Task :feature:home:testDebugUnitTest FAILED\nBUILD FAILED"
        self.fake_gradlew(self.root, {"verifyRoborazzi": (failed, 1)})
        diff = gates.verify_screenshots(self.root, tasks, timeout_s=60)
        self.assertEqual(diff.status, "DIFFERENT")
        self.assertEqual(diff.folders, ["feature/home/build/outputs/roborazzi"])
        self.assertIn("record new ones only after you have looked", diff.message)
        self.fake_gradlew(self.root, {"verifyRoborazzi": ("SDK location not found.", 1)})
        self.assertEqual(gates.verify_screenshots(self.root, tasks, timeout_s=60).status, "ERROR")
        self.assertEqual(gates.verify_screenshots(self.root, {}, timeout_s=60).status, "SKIPPED")


def result(stdout: str = "", code: int = 0) -> proc.Result:
    return proc.Result([], code, stdout, "", 0.1)


class FakeAdb:
    """Answers adb commands from a script, and records them."""

    def __init__(self, devices: str, crashes: str = "", alive: bool = True) -> None:
        self.devices = devices
        self.crashes = crashes
        self.alive = alive
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str], **_: Any) -> proc.Result:
        self.calls.append(argv)
        args = argv[1:]
        if args[:1] == ["devices"]:
            return result(self.devices)
        if "date" in args:
            return result("1734000500\n")
        if "monkey" in args:
            return result("Events injected: 1\n")
        if "logcat" in args:
            return result(self.crashes)
        if "pidof" in args:
            return result("5151\n" if self.alive else "", 0 if self.alive else 1)
        return result()


DEVICES = "List of devices attached\nemulator-5554  device product:sdk model:Pixel_8 device:emu\n"


class DeviceTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "shop")
        self.project = shop(self.root)
        self.cfg: dict[str, Any] = {"project": {"variant": "debug"}, "device": {"smoke_seconds": 0}}
        meta = self.root / "app/build/outputs/apk/debug/output-metadata.json"
        meta.parent.mkdir(parents=True)
        meta.write_text(
            json.dumps({"applicationId": "com.shop.app.debug", "variantName": "debug"}),
            encoding="utf-8",
        )

    def test_parse_devices_and_crashes(self) -> None:
        listed = device.parse_devices(DEVICES + "R58M  unauthorized usb:1\n")
        self.assertEqual(
            [(d.serial, d.state) for d in listed],
            [("emulator-5554", "device"), ("R58M", "unauthorized")],
        )
        self.assertEqual(listed[0].label, "Pixel 8")
        crashes = device.parse_crashes(CRASH_LOG, "com.shop.app", since=1734000500)
        self.assertEqual(len(crashes), 1)
        self.assertEqual(
            crashes[0].short(),
            "java.lang.NullPointerException: user was null at "
            "com.shop.home.HomeModel.load(HomeModel.kt:42)",
        )
        self.assertEqual(len(device.parse_crashes(CRASH_LOG, None)), 2)
        self.assertEqual(
            device.application_id(self.project.modules[":app"], "debug"), "com.shop.app.debug"
        )
        self.assertEqual(
            device.application_id(self.project.modules[":app"], "release"), "com.shop.app"
        )

    def run_smoke(self, adb: FakeAdb, install_ok: bool = True) -> device.SmokeResult:
        self.installs: list[tuple[list[str], dict[str, str]]] = []

        def install(root: Path, tasks: list[str], timeout: float, wait: float, env: Any) -> Any:
            self.installs.append((tasks, env))
            return result("BUILD SUCCESSFUL", 0 if install_ok else 1)

        with (
            mock.patch.object(device, "adb_path", return_value="adb"),
            mock.patch.object(device.proc, "run", side_effect=adb),
        ):
            return device.smoke_launch(
                self.root, self.project, self.cfg, timeout_s=60, install=install
            )

    def test_smoke_launch(self) -> None:
        adb = FakeAdb(DEVICES)
        ok = self.run_smoke(adb)
        self.assertEqual(ok.status, "PASS", ok.message)
        self.assertIn("opened on Pixel 8", ok.message)
        self.assertEqual(
            self.installs, [([":app:installDebug"], {"ANDROID_SERIAL": "emulator-5554"})]
        )
        opened = next(call for call in adb.calls if "monkey" in call)
        self.assertEqual(opened[:6], ["adb", "-s", "emulator-5554", "shell", "monkey", "-p"])
        self.assertEqual(opened[6], "com.shop.app.debug")
        crashed = self.run_smoke(FakeAdb(DEVICES, CRASH_LOG, alive=False))
        self.assertEqual(crashed.status, "FAIL")
        self.assertIn("crashed on launch on Pixel 8", crashed.message)
        self.assertIn("HomeModel.kt:42", crashed.message)
        assert crashed.crash is not None
        self.assertIn("FATAL EXCEPTION: main", crashed.crash.lines[0])

    def test_smoke_launch_skips_without_a_clear_device(self) -> None:
        none = self.run_smoke(FakeAdb("List of devices attached\n"))
        self.assertEqual(none.status, "SKIPPED")
        self.assertIn("no device or emulator is connected", none.message)
        self.assertEqual(self.installs, [], "nothing is installed")
        two = self.run_smoke(FakeAdb(DEVICES + "R58M  device model:S24\n"))
        self.assertIn("set device.serial to one of: emulator-5554, R58M", two.message)
        self.cfg["device"]["serial"] = "R58M"
        chosen = self.run_smoke(FakeAdb(DEVICES + "R58M  device model:S24\n"))
        self.assertIn("opened on S24", chosen.message)
        self.assertEqual(self.installs[0][1], {"ANDROID_SERIAL": "R58M"})
        self.cfg["device"]["serial"] = ""
        failed = self.run_smoke(FakeAdb(DEVICES), install_ok=False)
        self.assertEqual(failed.status, "SKIPPED")
        self.assertIn(":app:installDebug failed", failed.message)
        with mock.patch.object(device, "adb_path", return_value=None):
            no_adb = device.smoke_launch(self.root, self.project, self.cfg, timeout_s=60)
        self.assertEqual(no_adb.message, "Smoke launch skipped: adb was not found.")

    def test_a_busy_device_is_skipped(self) -> None:
        held = device.LockBusy(self.tmp / "device.lock", {"purpose": "another smoke launch"})
        with mock.patch.object(device, "file_lock", side_effect=held):
            busy = self.run_smoke(FakeAdb(DEVICES))
        self.assertEqual(busy.message, "Smoke launch skipped: the device is busy.")

    def test_doctor_line(self) -> None:
        from mobile_harness.doctor import device_checks

        self.assertEqual(device_checks(self.root, {"device": {}}), [])
        on = {"device": {"smoke_launch": True, "crash_capture": True}}
        with (
            mock.patch.object(device, "adb_path", return_value="adb"),
            mock.patch.object(device.proc, "run", side_effect=FakeAdb(DEVICES)),
        ):
            ready = device_checks(self.root, on)
        self.assertEqual([line.ok for line in ready], [True])
        self.assertIn(
            "Pixel 8 (emulator-5554) for smoke launch and crash capture", ready[0].render()
        )
        with (
            mock.patch.object(device, "adb_path", return_value="adb"),
            mock.patch.object(device.proc, "run", side_effect=FakeAdb("List of devices attached")),
        ):
            waiting = device_checks(self.root, on)
        self.assertEqual([line.ok for line in waiting], [None])
        with mock.patch.object(device, "adb_path", return_value=None):
            missing = device_checks(self.root, on)
        self.assertEqual([line.ok for line in missing], [False])

    def test_capture_point_and_crashes(self) -> None:
        adb = FakeAdb(DEVICES, CRASH_LOG)
        with (
            mock.patch.object(device, "adb_path", return_value="adb"),
            mock.patch.object(device.proc, "run", side_effect=adb),
        ):
            point = device.capture_point(self.root, self.project, self.cfg)
            assert point is not None
            self.assertEqual(point["since"], 1734000500.0)
            self.assertEqual(point["app_id"], "com.shop.app.debug")
            crashes = device.captured_crashes(self.root, point)
        self.assertEqual([c.process for c in crashes], ["com.shop.app.debug"])
