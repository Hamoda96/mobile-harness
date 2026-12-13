from __future__ import annotations

import json
import stat
import sys
import unittest
from pathlib import Path

from mobile_harness.core import snapshot
from mobile_harness.detectors.base import build_context
from mobile_harness.platforms.android import doctor
from mobile_harness.platforms.android.checks import (
    parse_output,
    plan_checks,
    run_checks,
    split_variant,
    strings_parity,
)
from mobile_harness.platforms.android.project import load
from mobile_harness.platforms.detect import detect

from .helpers import TempHomeTestCase, git, make_repo

SETTINGS = """
pluginManagement { repositories { google() } }
rootProject.name = "Shop"
include(":app")
include(":core:data", ":core:ui")
include(":feature:orders")
// include(":old")
project(":legacy").projectDir = file("libs/legacy")
include(":legacy")
"""
APP = """
plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.hilt)
}
android {
    namespace = "com.shop.app"
    flavorDimensions += "tier"
    productFlavors {
        create("free") { dimension = "tier" }
        create("paid") { dimension = "tier" }
    }
}
dependencies {
    implementation(project(":feature:orders"))
    implementation(projects.core.ui)
}
"""
ORDERS = """
plugins { id("com.android.library"); kotlin("android") }
dependencies { implementation(project(":core:data")) }
"""
DATA = """plugins { id("org.jetbrains.kotlin.jvm") }"""
UI = """plugins { id("com.android.library"); id("org.jetbrains.kotlin.android") }
dependencies { api(project(":core:data")) }"""
LEGACY = """plugins { id 'com.android.library' }"""


class AndroidProjectTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "shop")
        files = {
            "settings.gradle.kts": SETTINGS,
            "app/build.gradle.kts": APP,
            "feature/orders/build.gradle.kts": ORDERS,
            "core/data/build.gradle.kts": DATA,
            "core/ui/build.gradle.kts": UI,
            "libs/legacy/build.gradle": LEGACY,
            "gradle/libs.versions.toml": '[versions]\nhilt = "2.52"\n',
        }
        for rel, text in files.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def test_modules_plugins_and_dependencies(self) -> None:
        project = load(self.root)
        assert project is not None
        self.assertEqual(
            sorted(project.modules),
            [":app", ":core:data", ":core:ui", ":feature:orders", ":legacy"],
        )
        app = project.modules[":app"]
        self.assertTrue(app.is_app)
        self.assertEqual(app.flavors, ["free", "paid"])
        self.assertEqual(app.depends_on, {":feature:orders", ":core:ui"})
        self.assertEqual(app.namespace, "com.shop.app")
        self.assertIn("compose", project.uses)
        self.assertIn("hilt", project.uses)
        self.assertEqual(project.modules[":legacy"].dir, self.root / "libs/legacy")
        self.assertIn("jvm", project.modules[":core:data"].plugins)

    def test_module_for_file_and_dependents(self) -> None:
        project = load(self.root)
        assert project is not None
        owner = project.module_for("core/data/src/main/kotlin/Repo.kt")
        self.assertEqual(owner.path if owner else None, ":core:data")
        self.assertEqual(
            project.dependents({":core:data"}), {":feature:orders", ":core:ui", ":app"}
        )

    def test_plan_for_a_data_change(self) -> None:
        project = load(self.root)
        assert project is not None
        plan = plan_checks(project, ["core/data/src/main/kotlin/Repo.kt"], "freeDebug")
        self.assertIn(":core:data:compileKotlin", plan.compile)
        self.assertIn(":app:compileFreeDebugKotlin", plan.compile)
        self.assertIn(":feature:orders:compileDebugKotlin", plan.compile)
        self.assertEqual(plan.test, [":core:data:test"])
        self.assertEqual(plan.lint, [])
        self.assertEqual(plan.why[":app"], "depends on a changed module")

    def test_plan_for_an_app_change_and_build_logic(self) -> None:
        project = load(self.root)
        assert project is not None
        plan = plan_checks(project, ["app/src/main/java/Home.kt"], "freeDebug", lint=True)
        self.assertEqual(plan.compile, [":app:compileFreeDebugKotlin"])
        self.assertEqual(plan.test, [":app:testFreeDebugUnitTest"])
        self.assertEqual(plan.lint, [":app:lintFreeDebug"])
        everything = plan_checks(project, ["gradle/libs.versions.toml"], "debug", lint=False)
        self.assertEqual(len(everything.compile), 5)
        self.assertIn(":legacy:compileDebugJavaWithJavac", everything.compile)

    def test_split_variant(self) -> None:
        self.assertEqual(split_variant("debug"), ("", "Debug"))
        self.assertEqual(split_variant("freeDebug"), ("free", "Debug"))
        self.assertEqual(split_variant("freeStagingRelease"), ("freeStaging", "Release"))

    def test_detect_android(self) -> None:
        (self.root / "app/src/main").mkdir(parents=True, exist_ok=True)
        result = detect(self.root)
        self.assertEqual(result.platforms, ["android"])

    def test_doctor_reports_missing_wrapper(self) -> None:
        checks = {c.name: c for c in doctor.run(self.root)}
        self.assertFalse(checks["Gradle wrapper"].ok)
        self.assertIn("JDK", checks)
        self.assertIn("Android SDK", checks)


class DetectOtherPlatformsTests(TempHomeTestCase):
    def test_flutter_and_react_native(self) -> None:
        flutter = self.tmp / "f"
        (flutter / "android").mkdir(parents=True)
        (flutter / "pubspec.yaml").write_text("dependencies:\n  flutter:\n    sdk: flutter\n")
        (flutter / "android" / "settings.gradle").write_text("include ':app'")
        self.assertEqual(detect(flutter).platforms, ["flutter"])
        rn = self.tmp / "rn"
        rn.mkdir()
        (rn / "package.json").write_text(
            json.dumps({"dependencies": {"expo": "54", "react-native": "0.81"}})
        )
        result = detect(rn)
        self.assertEqual(result.platforms, ["react-native"])
        self.assertTrue(result.expo)

    def test_ios_and_kmp(self) -> None:
        ios = self.tmp / "ios"
        (ios / "Shop.xcodeproj").mkdir(parents=True)
        self.assertEqual(detect(ios).platforms, ["ios"])
        kmp = self.tmp / "kmp"
        (kmp / "shared").mkdir(parents=True)
        (kmp / "iosApp" / "iosApp.xcodeproj").mkdir(parents=True)
        (kmp / "settings.gradle.kts").write_text('include(":shared", ":androidApp")')
        (kmp / "shared" / "build.gradle.kts").write_text(
            'plugins { kotlin("multiplatform"); id("com.android.library") }'
        )
        self.assertEqual(sorted(detect(kmp).platforms), ["android", "ios", "kmp"])


class OutputParsingTests(unittest.TestCase):
    def test_compiler_test_lint_and_environment_errors(self) -> None:
        root = Path("/work/shop").resolve()
        root_text = str(root).replace("\\", "/")
        output = "\n".join(
            [
                "> Task :app:compileDebugKotlin FAILED",
                f"e: file:///{root_text.lstrip('/')}/app/src/main/java/Home.kt:12:5 "
                "Unresolved reference 'foo'.",
                f"e: {root_text}/app/src/main/java/Old.kt: (7, 3): Type mismatch",
                f"{root_text}/core/src/A.java:3: error: cannot find symbol",
                "OrderTest > total() FAILED",
                f"{root_text}/app/src/main/AndroidManifest.xml:9: Error: Missing permission",
                "SDK location not found. Define a valid SDK location with an ANDROID_HOME",
            ]
        )
        problems = parse_output(output, root)
        shorts = [p.short() for p in problems]
        self.assertIn("[compile] app/src/main/java/Home.kt:12 Unresolved reference 'foo'.", shorts)
        self.assertIn("[compile] app/src/main/java/Old.kt:7 Type mismatch", shorts)
        self.assertIn("[compile] core/src/A.java:3 cannot find symbol", shorts)
        self.assertIn("[test] OrderTest > total() failed", shorts)
        self.assertTrue(any(p.kind == "lint" for p in problems))
        self.assertTrue(any(p.kind == "environment" for p in problems))
        self.assertFalse(any(p.kind == "task" for p in problems))


class StringsParityTests(TempHomeTestCase):
    def test_missing_arabic_translation(self) -> None:
        root = make_repo(self.tmp / "app")
        res = root / "app/src/main/res"
        (res / "values").mkdir(parents=True)
        (res / "values-ar").mkdir(parents=True)
        (res / "values/strings.xml").write_text(
            '<resources>\n<string name="hi">Hi</string>\n</resources>\n', encoding="utf-8"
        )
        (res / "values-ar/strings.xml").write_text(
            '<resources>\n<string name="hi">أهلا</string>\n</resources>\n',
            encoding="utf-8",
        )
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "init")
        base = snapshot.write_tree(root)
        (res / "values/strings.xml").write_text(
            '<resources>\n<string name="hi">Hi</string>\n'
            '<string name="empty_orders">No orders</string>\n</resources>\n'
        )
        head = snapshot.write_tree(root)
        findings = strings_parity(build_context(root, base, head))
        self.assertEqual(len(findings), 1)
        self.assertIn("empty_orders", findings[0].message)
        self.assertEqual(findings[0].file, "app/src/main/res/values-ar/strings.xml")


@unittest.skipIf(sys.platform == "win32", "uses a POSIX script as a fake gradlew")
class RunChecksTests(TempHomeTestCase):
    def fake_gradlew(self, root: Path, output: str, code: int) -> None:
        script = root / "gradlew"
        script.write_text(f"#!/bin/sh\necho '{output}'\nexit {code}\n")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)

    def test_pass_and_fail(self) -> None:
        root = make_repo(self.tmp / "shop")
        (root / "settings.gradle").write_text("include ':app'")
        (root / "app").mkdir()
        (root / "app/build.gradle").write_text("plugins { id 'com.android.application' }")
        project = load(root)
        assert project is not None
        plan = plan_checks(project, ["app/src/main/java/A.kt"], "debug")
        self.fake_gradlew(root, "BUILD SUCCESSFUL", 0)
        self.assertEqual(run_checks(root, plan).status, "PASS")
        self.fake_gradlew(root, "OrderTest > total() FAILED", 1)
        result = run_checks(root, plan)
        self.assertEqual(result.status, "FAIL")
        self.assertIn("OrderTest > total() failed", result.summary())
        self.fake_gradlew(root, "SDK location not found.", 1)
        self.assertEqual(run_checks(root, plan).status, "ENVIRONMENT")
        missing = (
            "Plugin [id: 'com.android.application', version: '9.4.1', apply: false] was not "
            "found in any of the following sources:"
        )
        script = root / "gradlew"
        script.write_text(f"#!/bin/sh\ncat <<'EOF'\n{missing}\nEOF\nexit 1\n")
        self.assertEqual(run_checks(root, plan).status, "ENVIRONMENT", "no network")
        edited = plan_checks(project, ["app/build.gradle"], "debug")
        self.assertEqual(run_checks(root, edited).status, "FAIL", "the change edited the build")


if __name__ == "__main__":
    unittest.main()
