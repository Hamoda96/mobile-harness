from __future__ import annotations

import unittest

from mobile_harness import config
from mobile_harness.config import toml_io
from mobile_harness.config.migrate import MigrationError, migrate
from mobile_harness.config.schema import (
    DEFAULT_GLOBAL,
    DEFAULT_PROJECT,
    SCHEMA_VERSION,
    deep_merge,
    validate,
    warnings,
)
from mobile_harness.paths import ProjectPaths, global_config_path

from .helpers import TempHomeTestCase


class TomlTests(unittest.TestCase):
    def test_round_trip_keeps_values_and_arabic_text(self) -> None:
        data = {
            "schema_version": 1,
            "lead": {"name": "حمودة", "provider": "claude", "enabled": True},
            "budget": {"S": 60000, "ratio": 0.5},
            "models": {"claude": {"qa": {"S": "", "M": "opus"}}},
            "paths": {"secrets": ["local.properties", "**/*.jks"]},
            "weird keys": {"a.b": "quoted"},
        }
        text = toml_io.dumps(data)
        self.assertIn("حمودة", text)
        self.assertEqual(toml_io.loads(text), data)

    def test_defaults_round_trip(self) -> None:
        for defaults in (DEFAULT_GLOBAL, DEFAULT_PROJECT):
            self.assertEqual(toml_io.loads(toml_io.dumps(defaults)), defaults)

    def test_rejects_unsupported_values(self) -> None:
        with self.assertRaises(TypeError):
            toml_io.dumps({"x": [{"a": 1}]})


class SchemaTests(unittest.TestCase):
    def test_defaults_are_valid(self) -> None:
        self.assertEqual(validate(DEFAULT_GLOBAL), [])

    def test_deep_merge_overrides_nested_keys_only(self) -> None:
        merged = deep_merge(DEFAULT_GLOBAL, {"lead": {"name": "Hamoda"}})
        self.assertEqual(merged["lead"]["name"], "Hamoda")
        self.assertEqual(merged["lead"]["provider"], "claude")
        self.assertEqual(DEFAULT_GLOBAL["lead"]["name"], "Lead")

    def test_validate_reports_problems(self) -> None:
        cfg = deep_merge(
            DEFAULT_GLOBAL,
            {
                "lead": {"provider": "nope"},
                "roles": {"qa": {"providers": []}},
                "device": {"tester": "robot"},
                "budget": {"S": -1},
            },
        )
        problems = "\n".join(validate(cfg))
        self.assertIn("lead.provider", problems)
        self.assertIn("roles.qa.providers is empty", problems)
        self.assertIn("device.tester", problems)
        self.assertIn("budget.S", problems)

    def test_validate_catches_roles_with_no_allowed_provider(self) -> None:
        cfg = deep_merge(
            DEFAULT_GLOBAL,
            {
                "privacy": {"allowed_providers": ["claude"]},
                "roles": {"qa": {"providers": ["codex", "agy"]}},
            },
        )
        self.assertTrue(any("roles.qa" in p for p in validate(cfg)))

    def test_warns_when_reviewer_shares_the_authors_vendor(self) -> None:
        same = deep_merge(DEFAULT_GLOBAL, {"roles": {"qa": {"providers": ["agy"]}}})
        self.assertTrue(warnings(same))
        self.assertEqual(warnings(DEFAULT_GLOBAL), [])
        # With agy left out of a project, Codex writes the code and would review it too.
        no_agy = deep_merge(
            DEFAULT_GLOBAL,
            {
                "roles": {"implementer": {"providers": ["agy", "codex"]}},
                "privacy": {"allowed_providers": ["claude", "codex"]},
            },
        )
        self.assertTrue(warnings(no_agy))


class MigrationTests(unittest.TestCase):
    def test_current_version_is_unchanged(self) -> None:
        cfg, changed = migrate({"schema_version": SCHEMA_VERSION})
        self.assertFalse(changed)
        self.assertEqual(cfg["schema_version"], SCHEMA_VERSION)

    def test_newer_version_is_refused(self) -> None:
        with self.assertRaises(MigrationError):
            migrate({"schema_version": SCHEMA_VERSION + 1})


class LoadSaveTests(TempHomeTestCase):
    def test_missing_files_give_defaults(self) -> None:
        self.assertEqual(config.load_global(), DEFAULT_GLOBAL)
        self.assertEqual(config.load_project(ProjectPaths(self.tmp / "app")), DEFAULT_PROJECT)

    def test_saved_values_override_defaults(self) -> None:
        cfg = config.load_global()
        cfg["lead"]["name"] = "Hamoda"
        config.save_global(cfg)
        self.assertTrue(global_config_path().exists())
        self.assertEqual(config.load_global()["lead"]["name"], "Hamoda")

    def test_project_overrides_global(self) -> None:
        paths = ProjectPaths(self.tmp / "app")
        config.save_project({"git": {"allow_commit": True}}, paths)
        merged = config.effective(config.load_global(), config.load_project(paths))
        self.assertTrue(merged["git"]["allow_commit"])
        self.assertFalse(merged["git"]["allow_push"])
        self.assertIn("paths", merged)


if __name__ == "__main__":
    unittest.main()
