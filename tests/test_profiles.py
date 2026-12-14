"""Provider profiles (global catalog, per-project choice), auth probing, and cooldown fixes."""

from __future__ import annotations

import io
import json
import os
import unittest
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from unittest import mock

from mobile_harness import cli, config, doctor
from mobile_harness.config.schema import DEFAULT_GLOBAL, deep_merge
from mobile_harness.core import flow
from mobile_harness.core.ledger import Ledger
from mobile_harness.core.tasks import Size, TaskType
from mobile_harness.debuglog import DebugLog
from mobile_harness.guard.policy import Policy, Verdict
from mobile_harness.paths import ProjectPaths
from mobile_harness.providers import profiles
from mobile_harness.providers.agy import AgyProvider
from mobile_harness.providers.base import AgentCall, AgentResult
from mobile_harness.providers.errors import ErrorKind
from mobile_harness.providers.fallback import Health, candidates
from mobile_harness.providers.runner import run_role
from mobile_harness.providers.schemas import QA
from mobile_harness.setup.prompts import Prompter

from .helpers import TempHomeTestCase, make_repo
from .test_providers import QA_PASS, FakeProvider

NOW = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


class AuthParseTests(unittest.TestCase):
    def test_claude_auth_json_and_fallbacks(self) -> None:
        ok = json.dumps(
            {
                "loggedIn": True,
                "email": "work@company.com",
                "authMethod": "claude.ai",
                "subscriptionType": "max",
                "configDirectory": "/tmp/claude-work",
            }
        )
        parsed = profiles.parse_claude_auth(ok)
        self.assertTrue(parsed.logged_in)
        self.assertEqual(parsed.email, "work@company.com")
        self.assertIn("claude.ai", parsed.method)
        self.assertIn("work@company.com", parsed.summary())

        logged_out = json.dumps({"loggedIn": False, "authMethod": "none"})
        self.assertFalse(profiles.parse_claude_auth(logged_out).logged_in)

        perm = profiles.parse_claude_auth("", "operation not permitted", returncode=1)
        self.assertIsNone(perm.logged_in)

    def test_codex_auth_output(self) -> None:
        ok = profiles.parse_codex_auth(
            "WARNING: something\nLogged in using ChatGPT\n", "", returncode=0
        )
        self.assertTrue(ok.logged_in)
        self.assertEqual(ok.method, "ChatGPT")
        self.assertEqual(ok.summary(), "signed in (ChatGPT)")

        no = profiles.parse_codex_auth("", "Not logged in", returncode=1)
        self.assertFalse(no.logged_in)

        perm = profiles.parse_codex_auth("", "Operation not permitted", returncode=1)
        self.assertIsNone(perm.logged_in)

    def test_agy_auth_output(self) -> None:
        ok = profiles.parse_agy_auth(
            "Signed in as mahmoud.m.hamoda@gmail.com (Google OAuth).\n", "", returncode=0
        )
        self.assertTrue(ok.logged_in)
        self.assertEqual(ok.email, "mahmoud.m.hamoda@gmail.com")
        self.assertEqual(ok.method, "Google OAuth")
        self.assertIn("mahmoud.m.hamoda@gmail.com", ok.summary())

        no = profiles.parse_agy_auth("", "Not signed in.", returncode=1)
        self.assertFalse(no.logged_in)


class ProfileConfigAndRuntimeTests(TempHomeTestCase):
    def test_validation_catches_invalid_profiles(self) -> None:
        bad = {
            "provider_profiles": {
                "agy": {"work": {"dir": "~/.agy-work", "email": "not-an-email"}},
                "claude": {"Bad Name": {"dir": "~/.claude-bad"}},
            },
            "providers": {"claude": "missing"},
        }
        found = profiles.problems(bad)
        self.assertTrue(any("agy.work.dir is not supported" in p for p in found), found)
        self.assertTrue(any("not an email" in p for p in found), found)
        self.assertTrue(any("Bad Name" in p for p in found), found)
        self.assertTrue(any("providers.claude is missing" in p for p in found), found)

        good = {
            "provider_profiles": {
                "claude": {"work": {"dir": "~/.claude-profiles/work", "email": "w@co.com"}},
                "codex": {"personal": {"dir": "~/.codex-profiles/personal"}},
                "agy": {"personal": {"email": "me@gmail.com"}},
            },
            "providers": {"claude": "work", "codex": "personal", "agy": "personal"},
        }
        self.assertEqual(profiles.problems(good), [])

    def test_discover_finds_default_and_profile_folders(self) -> None:
        home = self.tmp / "home"
        (home / ".claude-profiles" / "work").mkdir(parents=True)
        (home / ".claude-profiles" / "personal").mkdir(parents=True)
        (home / ".codex-profiles" / "client").mkdir(parents=True)

        def fake_status(provider: str, profile_dir: str = "", *, exe: str | None = None):
            return profiles.AuthStatus(
                provider, True, email=f"{provider}@example.com", config_dir=profile_dir
            )

        with (
            mock.patch("mobile_harness.providers.profiles.shutil.which", return_value="/usr/bin/x"),
            mock.patch.object(profiles, "auth_status", side_effect=fake_status),
        ):
            found = profiles.discover(["claude", "codex", "agy"], home=home)
        keys = [(d.provider, d.suggested_id, d.dir) for d in found]
        self.assertIn(("claude", "default", ""), keys)
        self.assertIn(("claude", "work", "~/.claude-profiles/work"), keys)
        self.assertIn(("claude", "personal", "~/.claude-profiles/personal"), keys)
        self.assertIn(("codex", "default", ""), keys)
        self.assertIn(("codex", "client", "~/.codex-profiles/client"), keys)
        self.assertIn(("agy", "default", ""), keys)

    def test_agy_precheck_blocks_wrong_signed_in_email(self) -> None:
        call = AgentCall("qa", "review", self.tmp, self.tmp / "w", expected_email="work@co.com")
        wrong = profiles.AuthStatus("agy", True, email="personal@gmail.com", method="Google OAuth")
        with (
            mock.patch.object(AgyProvider, "executable", return_value="/usr/bin/agy"),
            mock.patch.object(profiles, "auth_status", return_value=wrong),
        ):
            blocked = AgyProvider().precheck(call)
        assert blocked is not None
        self.assertEqual(blocked.error, ErrorKind.AUTH)
        self.assertIn("personal@gmail.com", blocked.error_message)
        self.assertIn("work@co.com", blocked.error_message)
        self.assertIn("agy logout && agy login", blocked.error_message)

    def test_harness_passes_profile_env_and_expected_email(self) -> None:
        root = make_repo(self.tmp / "repo")
        paths = ProjectPaths(root).ensure()
        work_claude = self.tmp / "claude-work"
        work_codex = self.tmp / "codex-work"
        global_cfg = config.load_global()
        global_cfg["provider_profiles"] = {
            "claude": {"work": {"dir": str(work_claude), "email": "work@co.com"}},
            "codex": {"work": {"dir": str(work_codex), "email": "codex@co.com"}},
            "agy": {"work": {"email": "agy-work@co.com"}},
        }
        global_cfg["providers"] = {"claude": "work", "codex": "work", "agy": "work"}
        global_cfg["roles"]["qa"]["providers"] = ["claude"]
        config.save_global(global_cfg)
        config.save_project({"project": {"platforms": ["android"]}}, paths)

        fake_claude = FakeProvider(
            "claude", "anthropic", [AgentResult("claude", ok=True, data=QA_PASS)]
        )
        h = flow.Harness.open(
            root,
            registry={
                "claude": fake_claude,
                "codex": FakeProvider("codex", "openai", []),
                "agy": FakeProvider("agy", "google", []),
            },
        )
        task = h.store.create("t", "req", flow.TaskType.FEATURE, flow.Size.M)
        outcome = h.run_agent(task, "qa", "review")
        self.assertTrue(outcome.ok)
        call = fake_claude.calls[0]
        self.assertEqual(call.env.get("CLAUDE_CONFIG_DIR"), str(work_claude))
        self.assertEqual(call.profile, "work")
        self.assertEqual(call.expected_email, "work@co.com")


class CooldownAndCliTests(TempHomeTestCase):
    def test_model_not_found_does_not_lock_provider_and_doctor_labels_clearly(self) -> None:
        health = Health(self.tmp / "providers.json")
        cfg = {
            "roles": {"qa": {"providers": ["codex", "claude"]}},
            "privacy": {"allowed_providers": ["codex", "claude"]},
        }
        bad_model = AgentResult(
            "codex",
            ok=False,
            error=ErrorKind.MODEL_NOT_FOUND,
            error_message="The model `gpt-999` does not exist",
        )
        good_claude = AgentResult("claude", ok=True, data=QA_PASS)
        registry = {
            "codex": FakeProvider("codex", "openai", [bad_model]),
            "claude": FakeProvider("claude", "anthropic", [good_claude]),
        }
        outcome = run_role(
            "qa",
            lambda name: AgentCall(
                "qa",
                "review",
                self.tmp,
                self.tmp / "w",
                schema=QA,
                model="gpt-999" if name == "codex" else None,
            ),
            cfg,
            registry=registry,
            health=health,
            ledger=Ledger(self.tmp / "usage.jsonl"),
            log=DebugLog(self.tmp / "debug"),
            task_id="001",
        )
        self.assertTrue(outcome.ok)
        self.assertIsNone(
            health.cooling_until("codex"),
            "a bad explicit model must not cool down the entire provider",
        )
        self.assertIn("gpt-999", outcome.explain())

        # Default model failure uses a short 10-minute cooldown (not 12h) and is labeled `model`.
        until = health.mark_failure(
            "codex",
            ErrorKind.MODEL_NOT_FOUND,
            now=NOW,
            detail="model gpt-6.2-sol not found",
        )
        self.assertEqual(until, NOW + timedelta(minutes=10))
        with mock.patch("mobile_harness.providers.fallback.datetime") as dt:
            dt.now.return_value = NOW + timedelta(minutes=1)
            dt.fromisoformat.side_effect = datetime.fromisoformat
            lines = doctor.cooldown_lines(health, "codex")
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].name, "codex model")
        self.assertNotIn("limit", lines[0].name)
        self.assertIn("gpt-6.2-sol", lines[0].detail)
        self.assertIn("providers reset codex", lines[0].fix)

    def test_cooldowns_are_scoped_per_profile(self) -> None:
        health = Health(self.tmp / "providers.json")
        health.mark_failure("claude", ErrorKind.USAGE_LIMIT, profile="personal")
        registry = {"claude": FakeProvider("claude", "anthropic", [])}

        personal_cfg = {
            "roles": {"qa": {"providers": ["claude"]}},
            "privacy": {"allowed_providers": ["claude"]},
            "providers": {"claude": "personal"},
        }
        work_cfg = {**personal_cfg, "providers": {"claude": "work"}}

        order_p, notes_p = candidates("qa", personal_cfg, registry, health)
        order_w, notes_w = candidates("qa", work_cfg, registry, health)
        self.assertEqual(order_p, [])
        self.assertTrue(any("claude (personal)" in n for n in notes_p))
        self.assertEqual(order_w, ["claude"])
        self.assertEqual(notes_w, [])

        self.assertEqual(health.clear("claude"), 1)
        self.assertIsNone(health.cooling_until("claude", profile="personal"))

    def test_cli_profiles_and_providers_reset_and_guard(self) -> None:
        root = make_repo(self.tmp / "cli_proj")
        paths = ProjectPaths(root).ensure()
        config.save_project({"project": {"platforms": ["android"]}}, paths)
        work_dir = self.tmp / "claude-work"

        def run_cli(*argv: str) -> tuple[int, str]:
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cli.main(list(argv))
            return code, buf.getvalue()

        fake_home = str(self.tmp / "fake_home")
        with (
            mock.patch.dict(os.environ, {"HOME": fake_home, "USERPROFILE": fake_home}),
            mock.patch("mobile_harness.cli.find_project_root", return_value=root),
            mock.patch.object(
                profiles,
                "auth_status",
                return_value=profiles.AuthStatus("claude", True, email="work@co.com"),
            ),
        ):
            code, out = run_cli(
                "profiles", "add", "claude", "work", "--dir", str(work_dir), "--default"
            )
            self.assertEqual(code, 0, out)
            self.assertIn("work@co.com", out)

            code, out = run_cli("profiles", "use", "claude", "work")
            self.assertEqual(code, 0, out)
            self.assertIn("This project uses claude profile work", out)

            code, out = run_cli("profiles", "list")
            self.assertEqual(code, 0, out)
            self.assertIn("this project", out)

            # Before installing hooks, profiles check catches the missing guard in work_dir.
            code, out = run_cli("profiles", "check")
            self.assertEqual(code, 1, out)
            self.assertIn("claude guard (work): missing", out)

            # `rules sync --hooks` installs the guard in both default and custom profile dirs.
            code, out = run_cli("rules", "sync", "--hooks")
            self.assertEqual(code, 0, out)
            self.assertIn("guard installed for claude (work)", out)

            code, out = run_cli("profiles", "check")
            self.assertEqual(code, 0, out)
            self.assertIn("claude profile work [default]", out)

        Health().mark_failure("codex", ErrorKind.MODEL_NOT_FOUND, detail="bad model")
        code, out = run_cli("providers", "reset", "codex")
        self.assertEqual(code, 0, out)
        self.assertIn("Cleared 1 cooldown", out)
        self.assertIsNone(Health().cooling_until("codex"))

        # Guard policy: reading profiles is allowed; mutating asks.
        policy = Policy(root)
        self.assertEqual(
            policy.check_command("mobile-harness profiles list").verdict, Verdict.ALLOW
        )
        self.assertEqual(
            policy.check_command("mobile-harness profiles check").verdict, Verdict.ALLOW
        )
        self.assertEqual(
            policy.check_command("mobile-harness profiles use claude work").verdict, Verdict.ASK
        )
        self.assertEqual(
            policy.check_command("mobile-harness providers reset codex").verdict, Verdict.ALLOW
        )
        self.assertEqual(policy.check_command("harness claude").verdict, Verdict.ALLOW)
        self.assertEqual(policy.check_command("harness claude work").verdict, Verdict.ASK)
        self.assertEqual(policy.check_command("harness claude --global").verdict, Verdict.ASK)
        self.assertEqual(policy.check_command("harness setup global").verdict, Verdict.DENY)
        sub_policy = Policy(root, role="implementer")
        self.assertEqual(sub_policy.check_command("harness claude").verdict, Verdict.DENY)

    def test_harness_provider_shortcut_and_interactive_manager(self) -> None:
        from mobile_harness.providers import manage

        root = make_repo(self.tmp / "shortcut_proj")
        paths = ProjectPaths(root).ensure()
        config.save_project({"project": {"platforms": ["android"]}}, paths)
        work_dir = self.tmp / "claude-shipblu"

        global_cfg = deep_merge(
            DEFAULT_GLOBAL,
            {
                "provider_profiles": {
                    "claude": {
                        "personal": {"email": "me@gmail.com"},
                    }
                },
                "providers": {"claude": "personal"},
            },
        )
        config.save_global(global_cfg)

        def run_cli(*argv: str) -> tuple[int, str]:
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cli.main(list(argv))
            return code, buf.getvalue()

        def fake_auth(provider: str, profile_dir: str = "", **_kw: object) -> profiles.AuthStatus:
            if profile_dir:
                return profiles.AuthStatus(
                    provider, True, email="me@shipblu.com", method="claude.ai, team"
                )
            return profiles.AuthStatus(
                provider, True, email="me@gmail.com", method="claude.ai, pro"
            )

        fake_home = str(self.tmp / "fake_home2")
        with (
            mock.patch.dict(os.environ, {"HOME": fake_home, "USERPROFILE": fake_home}),
            mock.patch("mobile_harness.cli.find_project_root", return_value=root),
            mock.patch.object(profiles, "auth_status", side_effect=fake_auth),
        ):
            # Non-TTY `harness claude` prints saved emails and current project binding.
            with mock.patch("sys.stdin.isatty", return_value=False):
                code, out = run_cli("claude")
            self.assertEqual(code, 0, out)
            self.assertIn("me@gmail.com", out)
            self.assertIn("inherited from global default", out)

            # Interactive menu: add `shipblu`, assign to project, then Done.
            answers = iter(
                [
                    "3",  # Add a new account (Switch, Set Default, Add, Login, Remove, Done)
                    "shipblu",  # short name
                    str(work_dir),  # config dir
                    "y",  # use in this project now
                    "6",  # Done
                ]
            )
            spoken: list[str] = []
            prompter = Prompter(ask=lambda _q: next(answers), say=spoken.append)
            code = manage.manage_provider("claude", prompter, root)
            self.assertEqual(code, 0)
            transcript = "\n".join(spoken)
            self.assertIn("me@shipblu.com", transcript)
            self.assertIn("This project uses claude profile shipblu", transcript)

            # Direct switch: `harness claude personal` switches the project cleanly.
            code, out = run_cli("claude", "personal")
            self.assertEqual(code, 0, out)
            self.assertEqual(
                config.load_project(paths).get("providers", {}).get("claude"), "personal"
            )

            # Direct global switch: `harness claude shipblu --global` updates global default.
            code, out = run_cli("claude", "shipblu", "--global")
            self.assertEqual(code, 0, out)
            self.assertEqual(config.load_global().get("providers", {}).get("claude"), "shipblu")

            # Switching while an idle task is open is allowed (with a note), and does not reuse
            # the old profile's session ID on the next step.
            h = flow.Harness.open(root)
            start = flow.start_task(h, "Test switch", "Do something", TaskType.FEATURE, Size.S)
            self.assertTrue(start.ok)
            task = h.store.require_active()
            task.agents["implementer"] = {
                "provider": "claude",
                "profile": "personal",
                "session": "old-personal-session",
            }
            h.store.save(task)

            code, out = run_cli("claude", "shipblu")
            self.assertEqual(code, 0, out)
            self.assertIn("is open; its next step will use", out)

            seen: list[AgentCall] = []

            class CaptureClaude(FakeProvider):
                def run(self, call: AgentCall) -> AgentResult:
                    seen.append(call)
                    return super().run(call)

            h2 = flow.Harness.open(
                root,
                registry={
                    "claude": CaptureClaude(
                        "claude",
                        "anthropic",
                        [
                            AgentResult(
                                ok=True,
                                provider="claude",
                                session_id="new-shipblu-session",
                            )
                        ],
                    )
                },
            )
            h2.cfg["roles"]["implementer"]["providers"] = ["claude"]
            h2.run_agent(h2.store.require_active(), "implementer", "hello", write=True)
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0].profile, "shipblu")
            self.assertIsNone(seen[0].resume, "must not resume another profile's session")

            # Per-agent spend breakdown records the profile name too.
            runs = h2.ledger.runs(task.id)
            self.assertEqual(runs[0].get("profile"), "shipblu")
            from mobile_harness.core import report

            breakdown = "\n".join(report.spend_breakdown(runs))
            self.assertIn("claude/shipblu", breakdown)


if __name__ == "__main__":
    unittest.main()
