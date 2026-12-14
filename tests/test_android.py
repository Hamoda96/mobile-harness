from __future__ import annotations

import json
import stat
import sys
import unittest
from pathlib import Path

from mobile_harness.core import snapshot
from mobile_harness.detectors.base import build_context
from mobile_harness.platforms.android import device, doctor, gates, stack
from mobile_harness.platforms.android.checks import (
    parse_output,
    plan_checks,
    run_checks,
    split_variant,
    strings_parity,
)
from mobile_harness.platforms.android.project import load, translation_locales
from mobile_harness.platforms.detect import detect
from mobile_harness.skills import catalog as skills_catalog
from mobile_harness.sources import Sources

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

    def test_nested_strings_parity_ignores_non_locale_and_non_translatable(self) -> None:
        root = make_repo(self.tmp / "nested_i18n")
        res = root / "presentation/welcome/src/main/res"
        for sub in ("values", "values-ar", "values-night", "values-v31"):
            (res / sub).mkdir(parents=True)
            (res / sub / "strings.xml").write_text(
                '<resources>\n<string name="hi">Hi</string>\n</resources>\n', encoding="utf-8"
            )
        nested = root / "app/src/main/res/auth"
        for sub in ("values", "values-fr"):
            (nested / sub).mkdir(parents=True)
            (nested / sub / "strings.xml").write_text(
                '<resources>\n<string name="a">A</string>\n</resources>\n', encoding="utf-8"
            )
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "init")
        base = snapshot.write_tree(root)
        (res / "values/strings.xml").write_text(
            '<resources>\n<string name="hi">Hi</string>\n'
            '<string name="new_key">Welcome</string>\n'
            '<string name="brand" translatable="false">ShipBlu</string>\n</resources>\n',
            encoding="utf-8",
        )
        (nested / "values/strings.xml").write_text(
            '<resources>\n<string name="a">A</string>\n'
            '<string name="login">Login</string>\n</resources>\n',
            encoding="utf-8",
        )
        head = snapshot.write_tree(root)
        findings = strings_parity(build_context(root, base, head))
        by_file = {f.file: f.message for f in findings}
        self.assertEqual(
            sorted(by_file),
            [
                "app/src/main/res/auth/values-fr/strings.xml",
                "presentation/welcome/src/main/res/values-ar/strings.xml",
            ],
        )
        self.assertIn("new_key", by_file["presentation/welcome/src/main/res/values-ar/strings.xml"])
        self.assertNotIn(
            "brand", by_file["presentation/welcome/src/main/res/values-ar/strings.xml"]
        )
        self.assertIn("login", by_file["app/src/main/res/auth/values-fr/strings.xml"])

    def test_translation_locales_finds_nested_and_ignores_qualifiers_and_build(self) -> None:
        root = make_repo(self.tmp / "locales")
        paths = [
            "presentation/welcome/src/main/res/values-ar/strings.xml",
            "data-android/notifications/hms/src/main/res/values-en-rGB/strings.xml",
            "shared/src/androidMain/res/values-b+sr+Latn/strings.xml",
            "app/src/main/res/auth/values-fr/strings.xml",
            "app/src/main/res-feature/values-de/strings_feature.xml",
            "app/src/main/res/values-night/strings.xml",
            "app/src/main/res/values-v31/strings.xml",
            "app/src/main/res/values-sw600dp/strings.xml",
            "app/src/main/res/values-car/strings.xml",
            "app/src/androidTest/res/values-ja/strings.xml",
            "app/build/intermediates/res/values-zu/strings.xml",
        ]
        for rel in paths:
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("<resources/>\n", encoding="utf-8")
        self.assertEqual(translation_locales(root), ["ar", "b+sr+Latn", "de", "en-rGB", "fr"])


def _write_tree(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


class MultiModuleDiscoveryTests(TempHomeTestCase):
    def test_dynamic_settings_include_build_apply_from_and_conventions(self) -> None:
        root = make_repo(self.tmp / "ops")
        ops_kt = "ops-build-logic/convention/src/main/kotlin"
        kommon_kt = "kommon/build-logic/convention/src/main/kotlin"
        _write_tree(
            root,
            {
                "settings.gradle.kts": """
apply(from = "kommon/submodule.settings.gradle.kts")
private data class ProjectDeclaration(val name: String, val path: String = name.replace("-", "/"))
pluginManagement {
    includeBuild("ops-build-logic")
}
dependencyResolutionManagement {
    versionCatalogs {
        create("ops") { from(files("gradle/ops.versions.toml")) }
        create("libs") { from(files("kommon/gradle/libs.versions.toml")) }
    }
}
rootProject.name = "operations-mobile"
listOf(
    ProjectDeclaration("android-app"),
    ProjectDeclaration("data-platform"),
    ProjectDeclaration("data-database"),
    ProjectDeclaration("presentation-welcome", "presentation/welcome"),
).forEach { project ->
    include(":${project.name}")
    project(":${project.name}").projectDir = file(project.path)
}
""",
                "build.gradle.kts": """
plugins {
    alias(ops.plugins.android.library) apply false
    alias(ops.plugins.ktlint.gradle) apply false
}
subprojects {
    apply(plugin = rootProject.ops.plugins.ktlint.gradle.get().pluginId)
}
""",
                "gradle/ops.versions.toml": """
[versions]
androidGradlePlugin = "8.7.3"
kotlin = "2.1.0"
[plugins]
android-library = { id = "com.android.library", version.ref = "androidGradlePlugin" }
compose-compiler = { id = "org.jetbrains.kotlin.plugin.compose", version.ref = "kotlin" }
google-ksp = { id = "com.google.devtools.ksp", version = "2.1.0-1.0.29" }
kotlin-jvm = { id = "org.jetbrains.kotlin.jvm", version.ref = "kotlin" }
ktlint-gradle = { id = "org.jlleitschuh.gradle.ktlint", version = "12.1.0" }
sqldelight = { id = "app.cash.sqldelight", version = "2.0.2" }
roborazzi = { id = "io.github.takahirom.roborazzi", version = "1.30.0" }
""",
                "ops-build-logic/settings.gradle.kts": """
dependencyResolutionManagement {
    versionCatalogs { create("ops") { from(files("../gradle/ops.versions.toml")) } }
}
include(":convention")
""",
                "ops-build-logic/convention/build.gradle.kts": """
plugins { `kotlin-dsl` }
gradlePlugin {
    plugins {
        register("kotlinModule") {
            id = "kotlin.module"
            implementationClass = "KotlinModuleConventionPlugin"
        }
        register("sqldelightModule") {
            id = "sqldelight.module"
            implementationClass = "SqlDelightModuleConventionPlugin"
        }
        register("featureModule") {
            id = "feature.module"
            implementationClass = "FeatureModuleConventionPlugin"
        }
    }
    plugins {
        register("AndroidApplication") {
            id = "android.application"
            implementationClass = "AndroidApplicationConventionPlugin"
        }
        register("AndroidCompose") {
            id = "android.compose"
            implementationClass = "AndroidComposeConventionPlugin"
        }
        register("AndroidLibrary") {
            id = "android.library"
            implementationClass = "AndroidLibraryConventionPlugin"
        }
        register("AndroidPresentation") {
            id = "android.presentation"
            implementationClass = "AndroidPresentationConventionPlugin"
        }
    }
}
""",
                f"{ops_kt}/android/AndroidExtensions.kt": """
@file:Suppress("PackageDirectoryMismatch")
internal fun Project.configureAndroidApplication(ext: ApplicationExtension) = with(ext) {
    defaultConfig.minSdk = 24
}
internal fun Project.configureAndroidCompose(ext: CommonExtension) = with(ext) {
    buildFeatures.compose = true
}
""",
                f"{ops_kt}/android/AndroidApplicationConventionPlugin.kt": """
@file:Suppress("PackageDirectoryMismatch")
class AndroidApplicationConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply("com.android.application")
        pluginManager.apply("org.jetbrains.kotlin.android")
        configureAndroidApplication(extensions.getByType())
    }
}
""",
                f"{ops_kt}/android/AndroidLibraryConventionPlugin.kt": """
@file:Suppress("PackageDirectoryMismatch")
class AndroidLibraryConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply("com.android.library")
        pluginManager.apply("org.jetbrains.kotlin.android")
    }
}
""",
                f"{ops_kt}/android/AndroidComposeConventionPlugin.kt": """
@file:Suppress("PackageDirectoryMismatch")
class AndroidComposeConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply(catalog.plugin("compose-compiler"))
        configureAndroidCompose(extensions.getByType())
    }
}
""",
                f"{ops_kt}/FeatureModuleConventionPlugin.kt": """
class FeatureModuleConventionPlugin : Plugin<Project> {
    override fun apply(project: Project) = with(project) {
        pluginManager.apply("android.library")
        pluginManager.apply("android.compose")
        dependencies { add("implementation", project(":data-platform")) }
    }
}
""",
                f"{ops_kt}/android/AndroidPresentationConventionPlugin.kt": """
@file:Suppress("PackageDirectoryMismatch")
class AndroidPresentationConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply("feature.module")
        pluginManager.apply(catalog.plugin("google-ksp"))
        pluginManager.apply(catalog.plugin("roborazzi"))
    }
}
""",
                f"{ops_kt}/KotlinModuleConventionPlugin.kt": """
class KotlinModuleConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply {
            apply(catalog.plugin("kotlin-jvm"))
            apply(catalog.plugin("google-ksp"))
        }
        dependencies { add("implementation", project(":core-shared")) }
    }
}
""",
                f"{ops_kt}/SqlDelightModuleConventionPlugin.kt": """
class SqlDelightModuleConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply(catalog.plugin("sqldelight"))
    }
}
""",
                # Git submodule via chained apply(from = ...) with conditional includeBuild & KMP.
                "kommon/submodule.settings.gradle.kts": 'apply(from = "settings.gradle.kts")\n',
                "kommon/settings.gradle.kts": """
pluginManagement {
    includeBuild(
        if (rootProject.name == "kommon") {
            "build-logic"
        } else {
            "kommon/build-logic"
        }
    )
}
rootProject.name = "kommon"
include(":core-shared")
project(":core-shared").projectDir = file("core/shared")
""",
                "kommon/gradle/libs.versions.toml": """
[plugins]
kotlin-multiplatform = { id = "org.jetbrains.kotlin.multiplatform", version = "2.1.0" }
sqldelight = { id = "app.cash.sqldelight", version = "2.0.2" }
""",
                "kommon/build-logic/settings.gradle.kts": """
dependencyResolutionManagement {
    versionCatalogs { create("libs") { from(files("../gradle/libs.versions.toml")) } }
}
include(":convention")
""",
                "kommon/build-logic/convention/build.gradle.kts": """
plugins { `kotlin-dsl` }
gradlePlugin {
    plugins {
        register("commonModule") {
            id = "common.module"
            implementationClass = "CommonModuleConventionPlugin"
        }
        register("androidTargetModule") {
            id = "android.target.library"
            implementationClass = "AndroidTargetLibraryConventionPlugin"
        }
        register("iosTargetModule") {
            id = "ios.target.library"
            implementationClass = "IosTargetLibraryConventionPlugin"
        }
        register("sqldelightModule") {
            id = "sqldelight.module"
            implementationClass = "SQLDelightConventionPlugin"
        }
    }
}
""",
                f"{kommon_kt}/CommonModuleConventionPlugin.kt": """
class CommonModuleConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply(catalog.plugin("kotlin-multiplatform"))
    }
}
""",
                f"{kommon_kt}/AndroidTargetLibraryConventionPlugin.kt": """
class AndroidTargetLibraryConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply("common.module")
        pluginManager.apply("com.android.library")
        extension.androidTarget {}
    }
}
""",
                f"{kommon_kt}/IosTargetLibraryConventionPlugin.kt": """
class IosTargetLibraryConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply("common.module")
        extension.iosX64()
        extension.iosArm64()
        extension.iosSimulatorArm64()
    }
}
""",
                f"{kommon_kt}/SQLDelightConventionPlugin.kt": """
class SQLDelightConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply(catalog.plugin("sqldelight"))
        pluginManager.apply("common.module")
    }
}
""",
                "android/app/build.gradle.kts": """
plugins {
    id("android.application")
    id("android.compose")
}
android { defaultConfig { applicationId = "com.ops.mobile" } }
dependencies { implementation(project(":presentation-welcome")) }
""",
                "data/platform/build.gradle.kts": 'plugins { id("kotlin.module") }\n',
                "data/database/build.gradle.kts": """
plugins {
    id("kotlin.module")
    id("sqldelight.module")
}
""",
                "presentation/welcome/build.gradle.kts": 'plugins { id("android.presentation") }\n',
                "presentation/welcome/src/main/res/values-ar/strings.xml": "<resources/>\n",
                "kommon/core/shared/build.gradle.kts": """
plugins {
    id("common.module")
    id("android.target.library")
    id("ios.target.library")
}
""",
                # An unincluded module directory on disk must not be falsely added.
                "feature/unused/build.gradle.kts": 'plugins { id("android.library") }\n',
            },
        )

        detection = detect(root)
        self.assertEqual(sorted(detection.platforms), ["android", "kmp"])

        project = load(root)
        assert project is not None
        self.assertEqual(
            sorted(project.modules),
            [
                ":android-app",
                ":core-shared",
                ":data-database",
                ":data-platform",
                ":presentation-welcome",
            ],
        )
        self.assertEqual(
            sorted(p.relative_to(root).as_posix() for p in project.included_builds),
            ["kommon/build-logic", "ops-build-logic"],
        )

        app = project.modules[":android-app"]
        self.assertTrue(app.is_app)
        self.assertTrue(app.has_kotlin)
        self.assertIn("compose", app.plugins)
        self.assertEqual(device.app_module(project), app)
        self.assertEqual(device.application_id(app, "debug"), "com.ops.mobile")

        welcome = project.modules[":presentation-welcome"]
        self.assertTrue(welcome.is_android)
        self.assertTrue(welcome.has_kotlin)
        self.assertTrue({"library", "kotlin", "compose", "ksp"} <= welcome.plugins)
        self.assertIn(":data-platform", welcome.depends_on)

        # Scoped convention plugins: ops-build-logic's sqldelight.module does NOT apply KMP.
        db = project.modules[":data-database"]
        self.assertEqual(db.plugins, {"jvm", "kotlin", "ksp"})
        self.assertNotIn("kmp", db.plugins)

        shared = project.modules[":core-shared"]
        self.assertTrue({"kmp", "kotlin", "library"} <= shared.plugins)
        self.assertEqual(
            [t.name for t in shared.kmp_targets],
            ["android", "iosX64", "iosArm64", "iosSimulatorArm64"],
        )

        # Transitive dependents through convention-plugin dependencies.
        self.assertEqual(
            project.dependents({":core-shared"}),
            {":data-platform", ":data-database", ":presentation-welcome", ":android-app"},
        )

        # Style & screenshot tools resolved through included builds and convention plugins.
        found_gates = gates.find(project)
        self.assertEqual(found_gates.style, {"ktlint": []})
        self.assertEqual(found_gates.screenshots, {"Roborazzi": [":presentation-welcome"]})

        # Editing a file inside ops-build-logic triggers checks across all modules.
        build_change = plan_checks(
            project,
            ["ops-build-logic/convention/src/main/kotlin/android/AndroidExtensions.kt"],
            "debug",
        )
        self.assertIn(":android-app:compileDebugKotlin", build_change.compile)
        self.assertIn(":presentation-welcome:compileDebugKotlin", build_change.compile)
        self.assertIn(":data-platform:compileKotlin", build_change.compile)

        # Stack codegen picks up SQLDelight applied via convention plugin.
        stack_text = "\n".join(stack.describe(root, project, Sources(root)))
        self.assertIn("SQLDelight (from .sq files) in :data-database", stack_text)

        # Skills facts detect AGP < 9 from custom androidGradlePlugin key in ops.versions.toml.
        facts = skills_catalog.facts(root, detection.platforms)
        self.assertIn("agp-before-9", facts)
        self.assertIn("compose", facts)

    def test_precompiled_script_plugins_and_build_apply_from(self) -> None:
        root = make_repo(self.tmp / "precompiled")
        _write_tree(
            root,
            {
                "settings.gradle.kts": """
pluginManagement { includeBuild("build-logic") }
include(
    ":app",
    ":feature:home",
)
""",
                "build-logic/src/main/kotlin/com/acme/android-library.gradle.kts": """
package com.acme
plugins {
    id("com.android.library")
    id("org.jetbrains.kotlin.android")
}
""",
                "gradle/flavors.gradle.kts": """
android {
    productFlavors {
        create("free") {}
        create("pro") {}
    }
}
""",
                "app/build.gradle.kts": """
plugins { id("com.android.application"); kotlin("android") }
apply(from = "$rootDir/gradle/flavors.gradle.kts")
dependencies { implementation(project(":feature:home")) }
""",
                "feature/home/build.gradle.kts": """
plugins { id("com.acme.android-library") }
apply(from = "../../scripts/shared.gradle.kts")
""",
                "scripts/shared.gradle.kts": """
android { namespace = "com.acme.home" }
""",
            },
        )
        self.assertEqual(detect(root).platforms, ["android"])
        project = load(root)
        assert project is not None
        self.assertEqual(sorted(project.modules), [":app", ":feature:home"])
        home = project.modules[":feature:home"]
        self.assertTrue(home.is_android)
        self.assertTrue(home.has_kotlin)
        self.assertEqual(home.namespace, "com.acme.home")
        self.assertEqual(project.modules[":app"].flavors, ["free", "pro"])
        # Editing a script applied via `apply(from=...)` checks the applying module + dependents.
        plan = plan_checks(project, ["scripts/shared.gradle.kts"], "freeDebug", lint=False)
        self.assertIn(":feature:home:compileDebugKotlin", plan.compile)
        self.assertIn(":app:compileFreeDebugKotlin", plan.compile)

    def test_other_dynamic_settings_idioms_and_apply_cycles(self) -> None:
        # 1. Helper function + mapOf + bound list + listFiles + cyclic apply(from=...).
        root = make_repo(self.tmp / "dyn")
        _write_tree(
            root,
            {
                "settings.gradle.kts": """
apply(from = "gradle/extra.settings.gradle.kts")
fun includeModule(name: String, path: String = name.replace("-", "/")) {
    include(":$name")
    project(":$name").projectDir = file(path)
}
includeModule("app-main", "app")
val libs = listOf("auth", "billing")
libs.forEach { include(":lib:$it") }
mapOf(":core-net" to "core/net").forEach { (n, p) ->
    include(n)
    project(n).projectDir = file(p)
}
file("feature").listFiles()?.forEach { include(":feature:${it.name}") }
""",
                "gradle/extra.settings.gradle.kts": """
apply(from = "../settings.gradle.kts")
include(":extra")
""",
                "app/build.gradle.kts": 'plugins { id("com.android.application") }\n',
                "lib/auth/build.gradle.kts": 'plugins { id("com.android.library") }\n',
                "lib/billing/build.gradle.kts": 'plugins { id("com.android.library") }\n',
                "core/net/build.gradle.kts": 'plugins { kotlin("jvm") }\n',
                "feature/search/build.gradle.kts": 'plugins { id("com.android.library") }\n',
                "extra/build.gradle.kts": 'plugins { kotlin("jvm") }\n',
            },
        )
        project = load(root)
        assert project is not None
        self.assertEqual(
            sorted(project.modules),
            [":app-main", ":core-net", ":extra", ":feature:search", ":lib:auth", ":lib:billing"],
        )
        self.assertEqual(project.modules[":app-main"].dir, root / "app")
        self.assertEqual(project.modules[":core-net"].dir, root / "core/net")

        # 2. Opaque dynamic walk fallback (`rootDir.walkTopDown()`).
        walk_root = make_repo(self.tmp / "walk")
        _write_tree(
            walk_root,
            {
                "settings.gradle.kts": """
pluginManagement { includeBuild("build-logic") }
rootDir.walkTopDown().filter { it.name == "build.gradle.kts" }.forEach {
    include(pathFor(it))
}
""",
                "build-logic/build.gradle.kts": "plugins { `kotlin-dsl` }\n",
                "app/build.gradle.kts": 'plugins { id("com.android.application") }\n',
                "core/ui/build.gradle.kts": 'plugins { id("com.android.library") }\n',
            },
        )
        walked = load(walk_root)
        assert walked is not None
        self.assertEqual(sorted(walked.modules), [":app", ":core:ui"])

    def test_apply_false_does_not_falsely_detect_kmp_or_android(self) -> None:
        root = make_repo(self.tmp / "jvm_only")
        _write_tree(
            root,
            {
                "settings.gradle.kts": 'include(":server")\n',
                "build.gradle.kts": (
                    'plugins {\n    id("org.jetbrains.kotlin.multiplatform") apply false\n'
                    '    id("com.android.library") apply false\n}\n'
                ),
                "server/build.gradle.kts": 'plugins { kotlin("jvm") }\n',
            },
        )
        self.assertEqual(detect(root).platforms, [])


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
