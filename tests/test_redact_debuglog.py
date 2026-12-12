from __future__ import annotations

import json
import unittest
import zipfile
from datetime import date, timedelta

from mobile_harness.debuglog import DebugLog
from mobile_harness.redact import redact, redact_obj

from .helpers import TempHomeTestCase

FAKE_GH = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
FAKE_GOOGLE = "AIza" + "SyA1234567890abcdefghijklmnopqrstuv"


class RedactTests(unittest.TestCase):
    def test_known_token_shapes(self) -> None:
        text = f"token {FAKE_GH} and key {FAKE_GOOGLE} and AKIAABCDEFGHIJKLMNOP"
        out = redact(text)
        self.assertNotIn(FAKE_GH, out)
        self.assertNotIn(FAKE_GOOGLE, out)
        self.assertNotIn("AKIAABCDEFGHIJKLMNOP", out)
        self.assertIn("[REDACTED:github-token]", out)

    def test_assignments_in_config_files(self) -> None:
        text = 'storePassword=hunter22\nkeyPassword "abc"\n"api_key": "xyz123"\nname=app'
        out = redact(text)
        self.assertNotIn("hunter22", out)
        self.assertNotIn("xyz123", out)
        self.assertIn("name=app", out)

    def test_code_is_not_hidden(self) -> None:
        for line in (
            "val password: String",
            "val token = repository.getToken()",
            'storePassword = System.getenv("STORE_PASSWORD")',
            "apiKey = BuildConfig.API_KEY",
        ):
            self.assertEqual(redact(line), line)

    def test_secret_check_for_lines_of_code(self) -> None:
        from mobile_harness.redact import looks_like_secret

        fake_google = "AIza" + "SyA1234567890abcdefghijklmnopqrstuv"
        for line in (
            "storePassword=hunter22",
            'const val API_KEY = "abc123def456"',
            f'val key = "{fake_google}"',
            "Authorization: Bearer abc123def456ghi",
            "https://bob:s3cret@example.com/repo.git",
        ):
            self.assertTrue(looks_like_secret(line), line)
        for line in (
            "val password: String",
            'secrets = ["local.properties", "**/local.properties"]',
            'const val PREF_TOKEN = "auth_token"',
            "// Basic implementation of the screen",
            'url = uri("https://${user}:${token}@maven.example.com")',
            'password = "changeme123"',
        ):
            self.assertFalse(looks_like_secret(line), line)

    def test_private_keys_and_urls(self) -> None:
        key = "-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----"
        self.assertEqual(redact(key), "[REDACTED:private-key]")
        url = "https://user:s3cret@example.com/repo.git"
        self.assertNotIn("s3cret", redact(url))

    def test_emails_only_when_asked(self) -> None:
        text = "by dev@example.com"
        self.assertIn("dev@example.com", redact(text))
        self.assertNotIn("dev@example.com", redact(text, emails=True))

    def test_redact_obj_hides_sensitive_keys(self) -> None:
        data = {"password": "plain", "nested": [{"note": f"use {FAKE_GH}"}], "count": 3}
        out = redact_obj(data)
        self.assertEqual(out["password"], "[REDACTED]")
        self.assertNotIn(FAKE_GH, json.dumps(out))
        self.assertEqual(out["count"], 3)


class DebugLogTests(TempHomeTestCase):
    def test_event_is_written_without_secrets(self) -> None:
        log = DebugLog(self.tmp / "debug")
        log.event("agent_run", provider="claude", stderr=f"bad token {FAKE_GH}")
        files = log.files()
        self.assertEqual(len(files), 1)
        record = json.loads(files[0].read_text(encoding="utf-8").strip())
        self.assertEqual(record["kind"], "agent_run")
        self.assertNotIn(FAKE_GH, files[0].read_text(encoding="utf-8"))

    def test_disabled_log_writes_nothing(self) -> None:
        log = DebugLog(self.tmp / "debug", enabled=False)
        log.event("note", text="hello")
        self.assertEqual(log.files(), [])

    def test_clean_removes_old_days(self) -> None:
        folder = self.tmp / "debug"
        folder.mkdir()
        old = date.today() - timedelta(days=30)
        (folder / f"{old.isoformat()}.jsonl").write_text("{}\n")
        log = DebugLog(folder, retention_days=14)
        log.event("note", text="today")
        self.assertEqual(log.clean(), 1)
        self.assertEqual(len(log.files()), 1)

    def test_report_masks_emails(self) -> None:
        log = DebugLog(self.tmp / "debug")
        log.event("note", text="from dev@example.com")
        bundle = log.report(self.tmp / "report.zip")
        with zipfile.ZipFile(bundle) as archive:
            names = archive.namelist()
            self.assertIn("summary.json", names)
            content = "".join(archive.read(n).decode() for n in names)
        self.assertNotIn("dev@example.com", content)


if __name__ == "__main__":
    unittest.main()
