"""Kotlin Multiplatform: targets, source sets, the tasks a change needs, expect/actual."""

from __future__ import annotations

import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from mobile_harness import proc
from mobile_harness.core import snapshot
from mobile_harness.detectors.base import build_context
from mobile_harness.platforms import kmp
from mobile_harness.platforms.android import checks
from mobile_harness.platforms.android.project import _strip_comments, load
from mobile_harness.platforms.ios import checks as ios_checks
from mobile_harness.platforms.ios.project import load as load_ios

from .helpers import TempHomeTestCase, git, make_repo
from .ios_fixtures import classic_shop, write_files

SHARED = """plugins {
    kotlin("multiplatform")
    id("com.android.library")
}
kotlin {
    androidTarget()
    listOf(iosX64(), iosArm64(), iosSimulatorArm64()).forEach {
        it.binaries.framework { baseName = "Shared" }
    }
    jvm("desktop")
    // js(IR) is not used
}
android { namespace = "com.shop.shared" }
"""
FEATURE = """plugins {
    id("shop.kmp.library")
    alias(libs.plugins.androidKotlinMultiplatformLibrary)
}
kotlin {
    androidLibrary { namespace = "com.shop.feature" }
    sourceSets { commonMain.dependencies { implementation(project(":shared")) } }
}
"""
APP = """plugins { id("com.android.application"); kotlin("android") }
dependencies { implementation(project(":shared")) }
"""
LINUX = kmp.Host(mac=False, arm=False)
ARM_MAC = kmp.Host(mac=True, arm=True)
INTEL_MAC = kmp.Host(mac=True, arm=False)


def kmp_repo(root: Path) -> Path:
    return write_files(
        root,
        {
            "settings.gradle.kts": 'include(":shared", ":feature", ":androidApp")\n',
            "shared/build.gradle.kts": SHARED,
            "shared/src/commonMain/kotlin/Cart.kt": "class Cart\n",
            "shared/src/androidMain/kotlin/Platform.kt": "class AndroidThing\n",
            "shared/src/iosMain/kotlin/Platform.kt": "class IosThing\n",
            "shared/src/desktopMain/kotlin/Platform.kt": "class DesktopThing\n",
            "feature/build.gradle.kts": FEATURE,
            "feature/src/commonMain/kotlin/Home.kt": "class Home\n",
            "feature/src/androidMain/kotlin/Home.android.kt": "\n",
            "feature/src/iosMain/kotlin/Home.ios.kt": "\n",
            "androidApp/build.gradle.kts": APP,
            "androidApp/src/main/kotlin/Main.kt": "fun main() {}\n",
        },
    )


def names(targets: list[kmp.Target]) -> list[str]:
    return [t.name for t in targets]


class TargetTests(unittest.TestCase):
    def test_targets_from_the_build_file(self) -> None:
        found = kmp.targets(_strip_comments(SHARED))
        self.assertEqual(
            [(t.name, t.family) for t in found],
            [
                ("android", "android"),
                ("iosX64", "apple"),
                ("iosArm64", "apple"),
                ("iosSimulatorArm64", "apple"),
                ("desktop", "jvm"),
            ],
        )
        self.assertEqual(
            names(kmp.targets("kotlin { ios(); jvm(); wasmJs { browser() } }")),
            ["iosX64", "iosArm64", "jvm", "wasmJs"],
        )
        self.assertEqual(names(kmp.targets("kotlin { jvmToolchain(17) }")), [])
        self.assertTrue(kmp.is_android_library(FEATURE))
        self.assertFalse(kmp.is_android_library(SHARED))

    def test_source_sets(self) -> None:
        targets = kmp.targets(_strip_comments(SHARED))
        self.assertEqual(kmp.split_source_set("androidUnitTest"), ("android", True))
        self.assertEqual(kmp.split_source_set("iosMain"), ("ios", False))
        self.assertEqual(names(kmp.reaches("commonMain", targets)), names(targets))
        self.assertEqual(
            names(kmp.reaches("iosMain", targets)), ["iosX64", "iosArm64", "iosSimulatorArm64"]
        )
        self.assertEqual(names(kmp.reaches("appleMain", targets)), names(targets)[1:4])
        self.assertEqual(names(kmp.reaches("desktopTest", targets)), ["desktop"])
        self.assertEqual(names(kmp.reaches("androidUnitTest", targets)), ["android"])
        self.assertEqual(names(kmp.reaches("mobileMain", targets)), names(targets))
        self.assertEqual(kmp.source_set_of("shared", "shared/src/iosMain/kotlin/A.kt"), "iosMain")
        self.assertIsNone(kmp.source_set_of("shared", "shared/build.gradle.kts"))
        self.assertEqual(kmp.source_set_of("", "src/commonMain/A.kt"), "commonMain")

    def test_what_builds_where(self) -> None:
        targets = kmp.targets(_strip_comments(SHARED))
        chosen, skipped = kmp.buildable(targets, LINUX)
        self.assertEqual(names(chosen), ["android", "desktop"])
        self.assertEqual(names(skipped), ["iosX64", "iosArm64", "iosSimulatorArm64"])
        self.assertEqual(names(kmp.buildable(targets, ARM_MAC)[0])[-1], "iosSimulatorArm64")
        self.assertEqual(names(kmp.buildable(targets, INTEL_MAC)[0])[-1], "iosX64")
        device_only = kmp.targets("kotlin { iosArm64() }")
        self.assertEqual(names(kmp.buildable(device_only, ARM_MAC)[0]), ["iosArm64"])
        self.assertFalse(kmp.runs_tests(device_only[0], ARM_MAC), "a device target has no tests")


class PlanTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = kmp_repo(make_repo(self.tmp / "shop"))
        project = load(self.root)
        assert project is not None
        self.project = project

    def plan(self, changed: list[str], host: kmp.Host = LINUX) -> checks.CheckPlan:
        with mock.patch.object(kmp.Host, "here", return_value=host):
            return checks.plan_checks(self.project, changed, "debug", style=False)

    def test_modules_know_their_targets(self) -> None:
        feature = self.project.modules[":feature"]
        self.assertIn(
            "kmp", feature.plugins, "a convention plugin applies KMP: commonMain shows it"
        )
        self.assertEqual(
            [(t.name, t.kind) for t in feature.kmp_targets],
            [
                ("android", "android"),
                ("iosArm64", "iosArm64"),
                ("iosSimulatorArm64", "iosSimulatorArm64"),
                ("iosX64", "iosX64"),
            ],
        )
        self.assertEqual(self.project.modules[":androidApp"].kmp_targets, [])

    def test_shared_code_off_a_mac(self) -> None:
        plan = self.plan(["shared/src/commonMain/kotlin/Cart.kt"])
        self.assertEqual(
            plan.compile,
            [
                ":shared:compileDebugKotlinAndroid",
                ":shared:compileKotlinDesktop",
                ":androidApp:compileDebugKotlin",
                ":feature:compileAndroidMain",
            ],
        )
        self.assertEqual(plan.test, [":shared:desktopTest"], "shared code: one fast host")
        self.assertEqual(plan.lint, [":shared:lintDebug"])
        self.assertEqual(
            plan.not_built,
            [
                "Apple targets were not compiled here, they need a Mac: :shared (iosX64, "
                "iosArm64, iosSimulatorArm64); :feature (iosArm64, iosSimulatorArm64, iosX64)."
            ],
        )
        self.assertIn(":feature:compileAndroidMain", plan.guessed)
        self.assertNotIn(":androidApp:compileDebugKotlin", plan.guessed)

    def test_shared_code_on_a_mac(self) -> None:
        plan = self.plan(["shared/src/commonMain/kotlin/Cart.kt"], ARM_MAC)
        self.assertIn(":shared:compileKotlinIosSimulatorArm64", plan.compile)
        self.assertIn(":feature:compileKotlinIosSimulatorArm64", plan.compile)
        self.assertEqual(plan.not_built, [])
        ios = self.plan(["shared/src/iosMain/kotlin/Platform.kt"], ARM_MAC)
        self.assertEqual(
            ios.compile,
            [
                ":shared:compileKotlinIosSimulatorArm64",
                ":feature:compileKotlinIosSimulatorArm64",
            ],
            "the Android app and Android targets are not touched by iOS code",
        )
        self.assertEqual(ios.test, [":shared:iosSimulatorArm64Test"])

    def test_platform_code_reaches_its_targets_only(self) -> None:
        android = self.plan(["shared/src/androidMain/kotlin/Platform.kt"])
        self.assertEqual(
            android.compile,
            [
                ":shared:compileDebugKotlinAndroid",
                ":androidApp:compileDebugKotlin",
                ":feature:compileAndroidMain",
            ],
        )
        self.assertEqual(android.test, [":shared:testDebugUnitTest"])
        self.assertEqual(android.not_built, [])
        host_test = self.plan(["feature/src/androidHostTest/kotlin/HomeTest.kt"])
        self.assertEqual(host_test.test, [":feature:testAndroidHostTest"])
        build_file = self.plan(["shared/build.gradle.kts"])
        self.assertIn(":shared:compileKotlinDesktop", build_file.compile)

    def test_a_shared_module_that_uses_a_changed_plain_module(self) -> None:
        uses_core = 'implementation(project(":shared")); implementation(project(":core"))'
        write_files(
            self.root,
            {
                "settings.gradle.kts": 'include(":shared", ":feature", ":androidApp", ":core")\n',
                "core/build.gradle.kts": 'plugins { kotlin("jvm") }\n',
                "core/src/main/kotlin/Money.kt": "class Money\n",
                "feature/build.gradle.kts": FEATURE.replace(
                    'implementation(project(":shared"))', uses_core
                ),
            },
        )
        project = load(self.root)
        assert project is not None
        self.project = project
        plan = self.plan(["shared/src/iosMain/kotlin/Platform.kt", "core/src/main/kotlin/M.kt"])
        self.assertIn(":feature:compileAndroidMain", plan.compile, "core changed under it")
        self.assertNotIn(":androidApp:compileDebugKotlin", plan.compile, "uses neither")

    def test_changes_reach_apple_and_the_xcode_app(self) -> None:
        self.assertTrue(checks.changes_reach_apple(self.project, ["shared/src/commonMain/A.kt"]))
        self.assertFalse(checks.changes_reach_apple(self.project, ["shared/src/androidMain/A.kt"]))
        self.assertFalse(checks.changes_reach_apple(self.project, ["androidApp/src/main/A.kt"]))
        self.assertFalse(kmp.xcode_uses_kotlin(self.root))
        write_files(
            self.root,
            {
                "iosApp/iosApp.xcodeproj/project.pbxproj": 'shellScript = "cd \\"$SRCROOT/..\\" '
                '&& ./gradlew :shared:embedAndSignAppleFrameworkForXcode";\n'
            },
        )
        self.assertTrue(kmp.xcode_uses_kotlin(self.root))

    def test_an_unknown_guessed_task_is_dropped_with_a_note(self) -> None:
        plan = self.plan(["feature/src/commonMain/kotlin/Home.kt"])
        runs: list[list[str]] = []

        def gradle(root: Path, tasks: list[str], *_: Any, **__: Any) -> proc.Result:
            runs.append(list(tasks))
            if ":feature:compileAndroidMain" in tasks:
                return proc.Result(
                    [],
                    1,
                    "Cannot locate tasks that match ':feature:compileAndroidMain' as task "
                    "'compileAndroidMain' not found in project ':feature'.",
                    "",
                    0.1,
                )
            return proc.Result([], 0, "BUILD SUCCESSFUL", "", 0.1)

        with mock.patch.object(checks, "gradle", side_effect=gradle):
            result = checks.run_checks(self.root, plan)
        self.assertEqual(result.status, "PASS", result.summary())
        self.assertEqual(len(runs), 2)
        self.assertIn(
            "Skipped Kotlin Multiplatform tasks Gradle does not know: :feature:compileAndroidMain.",
            result.notes,
        )
        self.assertTrue(result.notes[0].startswith("Apple targets were not compiled here"))


class ExpectActualTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = kmp_repo(make_repo(self.tmp / "shop"))
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "shop")
        self.base = snapshot.write_tree(self.root)

    def findings(self) -> list[str]:
        project = load(self.root)
        assert project is not None
        head = snapshot.write_tree(self.root)
        ctx = build_context(self.root, self.base, head)
        return [
            f"{f.where()} {f.message}"
            for f in kmp.missing_actuals(ctx, checks.kmp_modules(project))
        ]

    def test_a_new_expect_needs_every_actual(self) -> None:
        write_files(
            self.root,
            {
                "shared/src/commonMain/kotlin/Platform.kt": (
                    "package shop\n\nexpect fun platformName(): String\n\n"
                    "internal expect class Clock() {\n    fun now(): Long\n}\n"
                ),
                "shared/src/androidMain/kotlin/Platform.android.kt": (
                    'actual fun platformName(): String = "Android"\n'
                    "internal actual class Clock actual constructor() {\n"
                    "    actual fun now(): Long = 0\n}\n"
                ),
            },
        )
        self.assertEqual(
            self.findings(),
            [
                "shared/src/commonMain/kotlin/Platform.kt:3 `expect` platformName has no "
                "`actual` for: iosX64, iosArm64, iosSimulatorArm64, desktop.",
                "shared/src/commonMain/kotlin/Platform.kt:5 `expect` Clock has no `actual` "
                "for: iosX64, iosArm64, iosSimulatorArm64, desktop.",
            ],
        )
        write_files(
            self.root,
            {
                "shared/src/iosMain/kotlin/Platform.ios.kt": (
                    'actual fun platformName(): String = "iOS"\n'
                    "internal actual typealias Clock = platform.Foundation.NSDate\n"
                ),
                "shared/src/desktopMain/kotlin/Platform.jvm.kt": (
                    'actual fun platformName(): String = "JVM"\n'
                    "internal actual class Clock actual constructor() { actual fun now() = 0L }\n"
                ),
            },
        )
        self.assertEqual(self.findings(), [])

    def test_old_expects_and_test_code_are_left_alone(self) -> None:
        write_files(
            self.root,
            {
                "shared/src/commonTest/kotlin/Fakes.kt": "expect fun fakeClock(): Long\n",
                "shared/src/commonMain/kotlin/Cart.kt": "class Cart\n// expect fun later()\n",
            },
        )
        self.assertEqual(self.findings(), [])


class DoctorTests(TempHomeTestCase):
    def test_modules_targets_and_what_needs_a_mac(self) -> None:
        from mobile_harness import doctor

        root = kmp_repo(make_repo(self.tmp / "shop"))
        lines = [line.render() for line in doctor.kmp_checks(root, LINUX)]
        self.assertEqual(
            lines[0],
            "✓ Kotlin Multiplatform: :feature (android, iosArm64, iosSimulatorArm64, iosX64); "
            ":shared (android, iosX64, iosArm64, iosSimulatorArm64, desktop)",
        )
        self.assertIn("Apple targets compile only on a Mac", lines[1])
        self.assertEqual(len(lines), 2)
        write_files(root, {"iosApp/Podfile": "pod 'shared', :path => '../shared'\n"})
        on_mac = [line.render() for line in doctor.kmp_checks(root, ARM_MAC)]
        self.assertEqual(len(on_mac), 2)
        self.assertIn("the Xcode app builds the shared framework", on_mac[1])
        empty = doctor.kmp_checks(make_repo(self.tmp / "empty"), LINUX)
        self.assertEqual(empty[0].ok, None)


class IosSharedTests(TempHomeTestCase):
    def test_the_app_builds_when_shared_kotlin_changes(self) -> None:
        root = classic_shop(make_repo(self.tmp / "shop"))
        project = load_ios(root)
        assert project is not None
        plan = ios_checks.plan_checks(project, ["shared/src/commonMain/A.kt"], shared=True)
        self.assertTrue(plan.build)
        self.assertEqual(plan.why, {"Shop": "shared Kotlin code changed"})
        self.assertEqual(plan.tests, [], "building the app is enough")
        self.assertFalse(ios_checks.plan_checks(project, ["shared/src/commonMain/A.kt"]).build)


if __name__ == "__main__":
    unittest.main()
