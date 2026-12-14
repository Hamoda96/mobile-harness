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
