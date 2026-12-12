"""Commit, branch and pull request conventions learned from git history."""

from __future__ import annotations

from pathlib import Path

from mobile_harness import conventions
from mobile_harness.conventions import Conventions, suggest_commit
from mobile_harness.platforms.android import project as android_project
from mobile_harness.platforms.android import stack
from mobile_harness.sources import Sources

from .helpers import TempHomeTestCase, git, make_repo


def commit_all(root: Path, *subjects: str) -> None:
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "Test")
    for subject in subjects:
        git(root, "commit", "-q", "--allow-empty", "-m", subject)


class DetectTests(TempHomeTestCase):
    def test_conventional_commits_branches_and_templates(self) -> None:
        root = make_repo(self.tmp / "app")
        commit_all(
            root,
            "feat(login): add biometric login",
            "fix(home): crash on rotate",
            "chore: bump dependencies",
            "Merge stuff",
            "feat(cart): totals",
        )
        for branch in ("feature/a", "feature/b", "fix/c", "fix/d", "dependabot/x", "dependabot/y"):
            git(root, "branch", branch)
        (root / ".github").mkdir()
        (root / ".github/pull_request_template.md").write_text("## What\n", encoding="utf-8")
        conv = conventions.detect(root)
        self.assertEqual(conv.commits, 5)
        self.assertEqual(conv.style, "conventional")
        self.assertFalse(conv.ticket_in_scope)
        self.assertEqual(sorted(conv.branch_prefixes), ["feature/", "fix/"])
        self.assertEqual(conv.pr_template, ".github/pull_request_template.md")
        lines = "\n".join(conventions.describe(conv))
        self.assertIn("Conventional Commits", lines)
        self.assertIn("feature/", lines)
        self.assertIn(".github/pull_request_template.md", lines)

    def test_ticket_first_style_and_its_format(self) -> None:
        root = make_repo(self.tmp / "app")
        commit_all(root, "[SR-1] Add login", "[SR-22] Fix crash", "[SR-3] UTF-8 names", "UTF-8 fix")
        conv = conventions.detect(root)
        self.assertEqual(conv.style, "ticket")
        self.assertEqual(conv.ticket_prefix, "SR")
        self.assertEqual(conv.ticket_format, "[{key}] ")
        self.assertIn("[SR-123] summary", "\n".join(conventions.describe(conv)))

    def test_ticket_keys_as_conventional_scopes(self) -> None:
        root = make_repo(self.tmp / "app")
        commit_all(root, "feat(SR-1): login", "fix(SR-2): crash", "chore: deps")
        conv = conventions.detect(root)
        self.assertTrue(conv.ticket_in_scope)

    def test_free_style_and_no_history(self) -> None:
        root = make_repo(self.tmp / "app")
        self.assertEqual(
            conventions.describe(conventions.detect(root)), ["- Commits: no history yet [unsure]"]
        )
        commit_all(root, "Added login", "fixed the crash", "more work")
        conv = conventions.detect(root)
        self.assertEqual(conv.style, "free")
        self.assertIn("[unsure]", conventions.describe(conv)[0])


class SuggestTests(TempHomeTestCase):
    def test_conventional(self) -> None:
        conv = Conventions(commits=10, style="conventional")
        self.assertEqual(
            suggest_commit(conv, task_type="feature", title="Add dark mode"), "feat: add dark mode"
        )
        self.assertEqual(
            suggest_commit(conv, task_type="bugfix", title="RTL crash in settings."),
            "fix: RTL crash in settings",
        )
        self.assertEqual(
            suggest_commit(conv, task_type="upgrade", title="Kotlin 2.3"), "build: kotlin 2.3"
        )
        scoped = Conventions(
            commits=10, style="conventional", ticket_in_scope=True, ticket_prefix="SR"
        )
        self.assertEqual(
            suggest_commit(scoped, task_type="feature", title="Login", request="Ticket SR-41"),
            "feat(SR-41): login",
        )

    def test_ticket_and_free(self) -> None:
        ticket = Conventions(
            commits=10, style="ticket", ticket_prefix="SR", ticket_format="{key}: "
        )
        self.assertEqual(
            suggest_commit(ticket, task_type="feature", title="SR-7 Login"), "SR-7: Login"
        )
        self.assertEqual(
            suggest_commit(ticket, task_type="feature", title="Login"), "SR-<number>: Login"
        )
        free = Conventions(commits=10, style="free")
        self.assertEqual(suggest_commit(free, task_type="feature", title="Login"), "Login")
        self.assertEqual(
            suggest_commit(free, task_type="feature", title="Hash", request="use SHA-256"),
            "Hash",
        )
        keyed = Conventions(commits=10, style="free", ticket_prefix="APP")
        self.assertEqual(
            suggest_commit(keyed, task_type="feature", title="Login", request="for APP-9"),
            "APP-9 Login",
        )


class StackTests(TempHomeTestCase):
    def test_catalog_entries_design_system_codegen_and_database(self) -> None:
        root = make_repo(self.tmp / "app")
        files = {
            "settings.gradle.kts": 'include(":app")\ninclude(":core:designsystem")\n',
            "app/build.gradle.kts": (
                'plugins { alias(libs.plugins.ksp); id("com.apollographql.apollo") }\n'
            ),
            "core/designsystem/build.gradle.kts": 'plugins { id("com.android.library") }\n',
            "gradle/libs.versions.toml": (
                '[libraries]\nhilt = { group = "com.google.dagger", name = "hilt-android" }\n'
                'room = { module = "androidx.room:room-runtime", version = "2.8.0" }\n'
                'nav3 = { group = "androidx.navigation3", name = "navigation3-ui" }\n'
                'robo = { group = "io.github.takahirom.roborazzi", name = "roborazzi" }\n'
                '[plugins]\ndetekt = { id = "io.gitlab.arturbosch.detekt" }\n'
            ),
            "build-logic/convention/src/main/kotlin/Ktlint.kt": (
                "// org.jlleitschuh.gradle.ktlint\n"
            ),
            "core/designsystem/src/main/kotlin/theme/Theme.kt": (
                "@Composable\nfun AppTheme(content: @Composable () -> Unit) "
                "{ MaterialTheme(content = content) }\n"
            ),
            "core/designsystem/src/main/kotlin/theme/Color.kt": "val Red = Color(0xFFFF0000)\n",
            "app/src/main/java/AppDatabase.kt": (
                "@Database(entities = [User::class, Post::class], version = 4)\n"
                "abstract class AppDatabase : RoomDatabase()\n"
                "val M = object : Migration(3, 4) {}\n"
            ),
            "app/schemas/AppDatabase/4.json": "{}\n",
        }
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        project = android_project.load(root)
        assert project is not None
        lines = "\n".join(stack.describe(root, project, Sources(root)))
        self.assertIn("- DI: Hilt", lines)
        self.assertIn("- Storage: Room", lines)
        self.assertIn("- Navigation: Navigation 3", lines)
        self.assertIn("Roborazzi", lines)
        self.assertIn("detekt, ktlint", lines)
        self.assertIn("Design system module: :core:designsystem", lines)
        self.assertIn("(Color.kt, Theme.kt)", lines)
        self.assertIn("KSP in :app", lines)
        self.assertIn("Apollo GraphQL", lines)
        self.assertIn("Room: AppDatabase, version 4, 2 entities", lines)
        self.assertIn("Room schemas: app/schemas", lines)
        self.assertIn("Migrations: 1 Migration object, 0 AutoMigrations", lines)

    def test_nothing_found(self) -> None:
        root = make_repo(self.tmp / "app")
        (root / "settings.gradle.kts").write_text('include(":app")\n', encoding="utf-8")
        project = android_project.load(root)
        assert project is not None
        lines = stack.describe(root, project)
        self.assertIn("- Nothing detected in the build files.", lines)
        self.assertNotIn("## Database", lines)


if __name__ == "__main__":
    import unittest

    unittest.main()
