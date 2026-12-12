from __future__ import annotations

import json
import os
import socket
import threading
import unittest

from mobile_harness.core import snapshot
from mobile_harness.core.locks import LockBusy, file_lock, pid_alive, try_acquire

from .helpers import TempHomeTestCase, git, make_repo


class SnapshotTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")
        (self.root / "a.txt").write_text("one\n")
        (self.root / ".gitignore").write_text("build/\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "init")

    def test_snapshot_leaves_index_and_status_alone(self) -> None:
        (self.root / "a.txt").write_text("two\n")
        (self.root / "new.txt").write_text("new\n")
        before = git(self.root, "status", "--porcelain")
        tree = snapshot.write_tree(self.root)
        self.assertEqual(git(self.root, "status", "--porcelain"), before)
        self.assertEqual(git(self.root, "show", f"{tree}:new.txt"), "new")
        self.assertEqual(git(self.root, "show", f"{tree}:a.txt"), "two")

    def test_ignored_files_are_not_in_the_snapshot(self) -> None:
        (self.root / "build").mkdir()
        (self.root / "build" / "out.bin").write_text("x")
        tree = snapshot.write_tree(self.root)
        names = git(self.root, "ls-tree", "-r", "--name-only", tree).splitlines()
        self.assertNotIn("build/out.bin", names)

    def test_large_untracked_files_are_skipped(self) -> None:
        (self.root / "huge.bin").write_bytes(b"x" * 100)
        (self.root / "small.txt").write_text("s")
        old_limit = snapshot.LARGE_FILE_BYTES
        snapshot.LARGE_FILE_BYTES = 50
        try:
            tree = snapshot.write_tree(self.root)
        finally:
            snapshot.LARGE_FILE_BYTES = old_limit
        names = git(self.root, "ls-tree", "-r", "--name-only", tree).splitlines()
        self.assertNotIn("huge.bin", names)
        self.assertIn("small.txt", names)

    def test_same_content_gives_same_hash(self) -> None:
        self.assertEqual(snapshot.write_tree(self.root), snapshot.write_tree(self.root))

    def test_changed_files_and_diff(self) -> None:
        base = snapshot.write_tree(self.root)
        (self.root / "a.txt").write_text("changed\n")
        (self.root / "b.txt").write_text("added\n")
        after = snapshot.write_tree(self.root)
        changes = {c.path: c.status for c in snapshot.changed_files(self.root, base, after)}
        self.assertEqual(changes, {"a.txt": "M", "b.txt": "A"})
        self.assertIn("+changed", snapshot.diff(self.root, base, after))

    def test_rollback_restores_only_agent_changes(self) -> None:
        (self.root / "mine.txt").write_text("user work\n")
        base = snapshot.write_tree(self.root)
        (self.root / "a.txt").write_text("agent edit\n")
        (self.root / "dir").mkdir()
        (self.root / "dir" / "agent.txt").write_text("agent file\n")
        agent = snapshot.write_tree(self.root)
        result = snapshot.rollback(self.root, base, agent)
        self.assertTrue(result.clean)
        self.assertEqual((self.root / "a.txt").read_text(), "one\n")
        self.assertFalse((self.root / "dir").exists())
        self.assertEqual((self.root / "mine.txt").read_text(), "user work\n")

    def test_rollback_keeps_files_the_user_changed_later(self) -> None:
        base = snapshot.write_tree(self.root)
        (self.root / "a.txt").write_text("agent edit\n")
        agent = snapshot.write_tree(self.root)
        (self.root / "a.txt").write_text("user fixed it\n")
        result = snapshot.rollback(self.root, base, agent)
        self.assertEqual(result.conflicts, ["a.txt"])
        self.assertEqual((self.root / "a.txt").read_text(), "user fixed it\n")

    def test_repo_without_commits(self) -> None:
        root = make_repo(self.tmp / "empty")
        self.assertIsNone(snapshot.head(root))
        (root / "x.txt").write_text("x")
        self.assertTrue(snapshot.write_tree(root))

    def test_ensure_excluded_is_idempotent(self) -> None:
        self.assertTrue(snapshot.ensure_excluded(self.root))
        self.assertFalse(snapshot.ensure_excluded(self.root))
        (self.root / ".mobile-harness").mkdir()
        (self.root / ".mobile-harness" / "x").write_text("x")
        self.assertEqual(git(self.root, "status", "--porcelain"), "")

    def test_git_version(self) -> None:
        self.assertGreaterEqual(snapshot.git_version(), (2, 23))


class LockTests(TempHomeTestCase):
    def test_second_holder_is_refused(self) -> None:
        path = self.tmp / "build.lock"
        with file_lock(path, "build"):
            with self.assertRaises(LockBusy) as ctx, file_lock(path, "build again"):
                pass
            self.assertIn("build", str(ctx.exception))
        self.assertFalse(path.exists())

    def test_stale_lock_from_dead_process_is_taken_over(self) -> None:
        path = self.tmp / "device.lock"
        holder = {"pid": 999999999, "host": socket.gethostname(), "since": "2020-01-01T00:00:00"}
        path.write_text(json.dumps(holder))
        self.assertTrue(try_acquire(path, "device"))

    def test_waits_for_release(self) -> None:
        path = self.tmp / "wait.lock"
        self.assertTrue(try_acquire(path, "first"))
        timer = threading.Timer(0.3, lambda: path.unlink())
        timer.start()
        with file_lock(path, "second", timeout_s=5, poll_s=0.05):
            pass
        timer.join()

    def test_pid_alive(self) -> None:
        self.assertTrue(pid_alive(os.getpid()))
        self.assertFalse(pid_alive(999999999))


if __name__ == "__main__":
    unittest.main()


class RacyEditTests(TempHomeTestCase):
    def test_same_size_edit_in_the_same_second_is_seen(self) -> None:
        from mobile_harness.core import snapshot as snap

        root = make_repo(self.tmp / "racy")
        git(root, "config", "core.trustctime", "false")  # like Windows: no ctime to fall back on
        target = root / "Db.kt"
        target.write_text("version = 1\n", encoding="utf-8")
        stamp = target.stat().st_mtime_ns - 5_000_000_000
        os.utime(target, ns=(stamp, stamp))
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "init")
        # The index was written in the same clock tick as the file's last change. Then git
        # cannot trust the file's size and time and compares its content, but only if the
        # snapshot keeps the index's time.
        os.utime(root / ".git" / "index", ns=(stamp, stamp))
        base = snap.write_tree(root)
        target.write_text("version = 2\n", encoding="utf-8")  # same size
        os.utime(target, ns=(stamp, stamp))  # and the same time, as on a fast machine
        self.assertNotEqual(snap.write_tree(root), base)
