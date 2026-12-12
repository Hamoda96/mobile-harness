from __future__ import annotations

import contextlib
import io
import sys
import unittest

from mobile_harness import proc
from mobile_harness.cli import main
from mobile_harness.paths import ProjectPaths, find_project_root, global_home

from .helpers import TempHomeTestCase, make_repo


class PathsTests(TempHomeTestCase):
    def test_global_home_follows_the_environment(self) -> None:
        self.assertEqual(global_home(), self.tmp / "home")

    def test_find_project_root_walks_up(self) -> None:
        root = make_repo(self.tmp / "app")
        nested = root / "feature" / "src"
        nested.mkdir(parents=True)
        self.assertEqual(find_project_root(nested), root.resolve())
        self.assertIsNone(find_project_root(self.tmp))

    def test_ensure_creates_the_project_folders(self) -> None:
        paths = ProjectPaths(self.tmp / "app").ensure()
        for folder in (paths.dir, paths.tasks_active, paths.debug, paths.approvals):
            self.assertTrue(folder.is_dir())


class ProcTests(unittest.TestCase):
    def test_success(self) -> None:
        result = proc.run([sys.executable, "-c", "print('hi')"])
        self.assertTrue(result.ok)
        self.assertEqual(result.stdout.strip(), "hi")

    def test_failure_does_not_raise(self) -> None:
        result = proc.run([sys.executable, "-c", "import sys; sys.exit(3)"])
        self.assertFalse(result.ok)
        self.assertEqual(result.returncode, 3)

    def test_missing_program(self) -> None:
        result = proc.run(["mobile-harness-no-such-program"])
        self.assertEqual(result.returncode, 127)

    def test_timeout(self) -> None:
        result = proc.run([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.5)
        self.assertTrue(result.timed_out)
        self.assertFalse(result.ok)


class CliTests(unittest.TestCase):
    def test_no_command_prints_help(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main([]), 0)
        self.assertIn("mobile-harness", out.getvalue())


if __name__ == "__main__":
    unittest.main()
