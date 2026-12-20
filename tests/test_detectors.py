from __future__ import annotations

import unittest

from mobile_harness.core import snapshot
from mobile_harness.detectors import Severity, run_all
from mobile_harness.detectors.base import parse_unified_diff
from mobile_harness.detectors.tampering import is_test

from .helpers import TempHomeTestCase, git, make_repo

ENTITY = """package app.data
import androidx.room.Entity
@Entity
data class Order(
    val id: Long,
    val total: Int,
)
"""
DATABASE = """@Database(entities = [Order::class], version = 1)
abstract class AppDb : RoomDatabase()
"""
TEST = """class OrderTest {
    @Test fun total() {
        assertEquals(3, total(1, 2))
        assertTrue(isValid())
    }
}
"""
GRADLE = """dependencies {
    implementation("com.google.dagger:hilt-android:2.52")
    implementation("io.coil-kt:coil-compose:2.7.0")
}
android { defaultConfig { minSdk = 24 } }
"""


class DiffParseTests(unittest.TestCase):
    def test_line_numbers(self) -> None:
        diff = (
            "diff --git a/x.kt b/x.kt\n--- a/x.kt\n+++ b/x.kt\n"
            "@@ -2,0 +3,2 @@\n+one\n+two\n@@ -10 +11 @@\n-old\n+new\n"
        )
        change = parse_unified_diff(diff)["x.kt"]
        self.assertEqual(change.added, [(3, "one"), (4, "two"), (11, "new")])
        self.assertEqual(change.removed, [(10, "old")])

    def test_test_paths(self) -> None:
        self.assertTrue(is_test("app/src/test/java/OrderTest.kt"))
        self.assertTrue(is_test("lib/feature/order_test.dart"))
        self.assertTrue(is_test("src/components/Button.test.tsx"))
        self.assertTrue(is_test("AppTests/OrderTests.swift"))
        self.assertFalse(is_test("app/src/main/java/Order.kt"))


class DetectorTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")
        files = {
            "app/src/main/java/app/data/Order.kt": ENTITY,
            "app/src/main/java/app/data/AppDb.kt": DATABASE,
            "app/src/test/java/app/OrderTest.kt": TEST,
            "app/build.gradle.kts": GRADLE,
            "app/src/main/AndroidManifest.xml": "<manifest>\n</manifest>\n",
            "app/src/test/snapshots/images/home.png": "png-bytes",
        }
        for rel, text in files.items():
            self.write(rel, text)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "init")
        self.base = snapshot.write_tree(self.root)

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def findings(self) -> list:
        head = snapshot.write_tree(self.root)
        return run_all(self.root, self.base, head)

    def messages(self) -> str:
        return "\n".join(
            f"{f.severity} {f.detector} {f.where()} {f.message}" for f in self.findings()
        )

    def test_no_changes_no_findings(self) -> None:
        self.assertEqual(self.findings(), [])

    def test_architecture_gate_runs_with_the_config(self) -> None:
        self.write(
            "app/src/main/java/app/ui/OrderViewModel.kt",
            "package app.ui\nimport retrofit2.Retrofit\nclass OrderViewModel\n",
        )
        head = snapshot.write_tree(self.root)
        found = [f for f in run_all(self.root, self.base, head) if f.detector == "architecture"]
        self.assertEqual([(f.severity, f.line) for f in found], [(Severity.WARNING, 2)])
        strict = run_all(self.root, self.base, head, cfg={"architecture": {"android": "mvvm-udf"}})
        self.assertIn(
            Severity.CRITICAL, [f.severity for f in strict if f.detector == "architecture"]
        )
        off = run_all(self.root, self.base, head, disabled=("architecture",))
        self.assertFalse([f for f in off if f.detector == "architecture"])

    def test_weakened_test_is_critical(self) -> None:
        self.write(
            "app/src/test/java/app/OrderTest.kt",
            TEST.replace("        assertTrue(isValid())\n", ""),
        )
        found = self.findings()
        self.assertTrue(
            any(f.severity == Severity.CRITICAL and "lost assertions" in f.message for f in found)
        )

    def test_an_assertion_swapped_for_another_is_named(self) -> None:
        # One assertion removed and another added: the count alone would hide it.
        self.write(
            "app/src/test/java/app/OrderTest.kt",
            TEST.replace("assertTrue(isValid())", "assertNotNull(order())"),
        )
        found = [f for f in self.findings() if f.detector == "test-tampering"]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].severity, Severity.WARNING)
        self.assertIn(
            "assertion was removed or rewritten: `assertTrue(isValid())`", found[0].message
        )
        self.assertTrue(found[0].escalate)

    def test_skip_and_always_true(self) -> None:
        self.write(
            "app/src/test/java/app/OrderTest.kt",
            TEST.replace("@Test fun total", "@Ignore @Test fun total").replace(
                "assertTrue(isValid())", "assertTrue(true)"
            ),
        )
        text = self.messages()
        self.assertIn("skipped, ignored or focused", text)
        self.assertIn("can never fail", text)

    def test_deleted_test_and_snapshot(self) -> None:
        (self.root / "app/src/test/java/app/OrderTest.kt").unlink()
        self.write("app/src/test/snapshots/images/home.png", "re-recorded png bytes")
        text = self.messages()
        self.assertIn("test file was deleted", text)
        self.assertIn("snapshot, golden image or lint baseline", text)

    def test_room_entity_without_migration(self) -> None:
        self.write(
            "app/src/main/java/app/data/Order.kt",
            ENTITY.replace("    val total: Int,\n", "    val total: Int,\n    val note: String,\n"),
        )
        found = [f for f in self.findings() if f.detector == "data-migration"]
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].escalate)

    def test_room_entity_with_migration_is_fine(self) -> None:
        self.write(
            "app/src/main/java/app/data/Order.kt",
            ENTITY.replace("    val total: Int,\n", "    val total: Int,\n    val note: String,\n"),
        )
        self.write(
            "app/src/main/java/app/data/AppDb.kt", DATABASE.replace("version = 1", "version = 2")
        )
        self.assertFalse([f for f in self.findings() if f.detector == "data-migration"])

    def test_store_impact(self) -> None:
        self.write(
            "app/src/main/AndroidManifest.xml",
            '<manifest>\n<uses-permission android:name="android.permission.CAMERA"/>\n'
            '<application android:usesCleartextTraffic="true">\n'
            '<activity android:exported="true"/>\n</application>\n</manifest>\n',
        )
        self.write(
            "app/build.gradle.kts",
            GRADLE.replace("minSdk = 24", "minSdk = 26").replace(
                "dependencies {",
                'dependencies {\n    implementation("com.squareup.okhttp3:okhttp:4.12.0")',
            ),
        )
        text = self.messages()
        self.assertIn("New permission: android.permission.CAMERA", text)
        self.assertIn("Cleartext", text)
        self.assertIn("exported", text)
        self.assertIn("minSdk changed from 24 to 26", text)
        self.assertIn("New dependency: com.squareup.okhttp3:okhttp:4.12.0", text)

    def test_stack_lock(self) -> None:
        self.write(
            "app/build.gradle.kts",
            GRADLE.replace(
                "dependencies {",
                'dependencies {\n    implementation("io.insert-koin:koin-android:4.0.0")',
            ),
        )
        self.assertIn("already uses Hilt", self.messages())

    def test_code_checks(self) -> None:
        self.write(
            "app/src/main/java/app/ui/Home.kt",
            'fun Home() {\n    Text("Your orders")\n'
            "    Box(Modifier.background(Color(0xFF112233)))\n"
            "    Row(Modifier.padding(left = 8.dp)) {}\n"
            '    val key = "AIza' + "SyA1234567890abcdefghijklmnopqrstuv" + '"\n}\n',
        )
        found = {f.detector for f in self.findings()}
        self.assertTrue({"i18n", "design-system", "rtl", "secrets"} <= found, found)

    def test_theme_files_may_define_colours(self) -> None:
        self.write("app/src/main/java/app/ui/theme/Color.kt", "val Brand = Color(0xFF112233)\n")
        self.assertFalse([f for f in self.findings() if f.detector == "design-system"])

    def test_custom_version_catalog_triggers_store_impact_and_stack_lock(self) -> None:
        self.write(
            "gradle/ops.versions.toml",
            '[libraries]\nkoin = { module = "io.insert-koin:koin-android", version = "4.0.0" }\n',
        )
        text = self.messages()
        self.assertIn("New library in the version catalog: io.insert-koin:koin-android", text)
        self.assertIn("already uses Hilt", text)


if __name__ == "__main__":
    unittest.main()


class ArchitectureGateTests(unittest.TestCase):
    """The layer rules read only the lines a change adds."""

    def findings(self, path: str, *lines: str, picks: dict | None = None, status: str = "M"):
        from pathlib import Path

        from mobile_harness.detectors import layers
        from mobile_harness.detectors.base import DiffContext, FileChange

        change = FileChange(status, path, added=[(i + 1, t) for i, t in enumerate(lines)])
        return layers.detect(DiffContext(Path("."), "a", "b", [change]), picks)

    def test_viewmodel_importing_retrofit_is_flagged(self) -> None:
        found = self.findings(
            "app/src/main/java/app/order/OrderViewModel.kt",
            "import kotlinx.coroutines.flow.Flow",
            "import retrofit2.http.GET",
        )
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].detector, "architecture")
        self.assertEqual(found[0].severity, Severity.WARNING)
        self.assertEqual(found[0].line, 2)
        self.assertIn("(retrofit2)", found[0].message)
        self.assertIn("repository", found[0].hint)

    def test_a_chosen_profile_makes_it_critical(self) -> None:
        line = "import androidx.room.Dao"
        path = "app/src/main/java/app/ui/order/OrderScreen.kt"
        self.assertEqual(
            self.findings(path, line, picks={"android": "mvvm-udf"})[0].severity, Severity.CRITICAL
        )
        # "existing" means no profile: the rule only warns.
        self.assertEqual(
            self.findings(path, line, picks={"android": "existing"})[0].severity,
            Severity.WARNING,
        )
        # A profile for another platform does not make Kotlin strict.
        self.assertEqual(
            self.findings(path, line, picks={"ios": "mvvm"})[0].severity, Severity.WARNING
        )

    def test_viewmodel_using_a_repository_passes(self) -> None:
        self.assertEqual(
            self.findings(
                "app/src/main/java/app/order/OrderViewModel.kt",
                "import app.data.OrderRepository",
                "import androidx.lifecycle.ViewModel",
            ),
            [],
        )

    def test_domain_importing_android_or_ui_is_flagged(self) -> None:
        found = self.findings(
            "shared/src/commonMain/kotlin/app/domain/GetOrders.kt",
            "import android.content.Context",
            "import app.ui.theme.Colors",
            "import androidx.annotation.VisibleForTesting",
            "import kotlinx.coroutines.flow.Flow",
        )
        self.assertEqual([f.line for f in found], [1, 2])

    def test_data_layer_and_tests_are_not_checked(self) -> None:
        self.assertEqual(
            self.findings("app/src/main/java/app/data/OrderApi.kt", "import retrofit2.http.GET"),
            [],
        )
        self.assertEqual(
            self.findings(
                "app/src/test/java/app/ui/OrderScreenTest.kt", "import okhttp3.mockwebserver.X"
            ),
            [],
        )
        self.assertEqual(
            self.findings("app/src/main/java/app/ui/Old.kt", "import retrofit2.X", status="D"),
            [],
        )

    def test_swift_rules(self) -> None:
        self.assertEqual(len(self.findings("App/Orders/OrdersView.swift", "import Alamofire")), 1)
        self.assertEqual(
            len(self.findings("App/Orders/OrdersView.swift", "  URLSession.shared.data(for: r)")),
            1,
        )
        self.assertEqual(len(self.findings("App/Domain/Order.swift", "import SwiftUI")), 1)
        self.assertEqual(self.findings("App/Domain/Order.swift", "import Foundation"), [])

    def test_flutter_rules(self) -> None:
        self.assertEqual(
            len(
                self.findings(
                    "lib/features/order/presentation/order_page.dart",
                    "import 'package:dio/dio.dart';",
                )
            ),
            1,
        )
        self.assertEqual(
            len(
                self.findings(
                    "lib/features/order/domain/order.dart",
                    "import 'package:flutter/material.dart';",
                )
            ),
            1,
        )
        self.assertEqual(
            self.findings(
                "lib/features/order/domain/order.dart", "import 'package:equatable/equatable.dart';"
            ),
            [],
        )

    def test_react_native_rules(self) -> None:
        self.assertEqual(
            len(self.findings("src/screens/Orders.tsx", "import axios from 'axios';")), 1
        )
        self.assertEqual(
            len(self.findings("src/domain/order.ts", "import { useState } from 'react';")), 1
        )
        self.assertEqual(
            self.findings("src/screens/Orders.tsx", "import { useOrders } from '../data/orders';"),
            [],
        )
