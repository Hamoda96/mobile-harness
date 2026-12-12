"""The models each CLI offers, the allowed list, and the agy quota check before a run."""

from __future__ import annotations

import json
import os
import stat
import sys
from datetime import UTC, datetime
from typing import Any
from unittest import mock

from mobile_harness.core.ledger import Ledger
from mobile_harness.debuglog import DebugLog
from mobile_harness.guard.policy import Policy, Verdict
from mobile_harness.providers import agy as agy_module
from mobile_harness.providers import models
from mobile_harness.providers.agy import AgyProvider, blocking, parse_usage
from mobile_harness.providers.base import AgentCall, AgentResult
from mobile_harness.providers.errors import ErrorKind
from mobile_harness.providers.fallback import Health
from mobile_harness.providers.runner import run_role
from mobile_harness.providers.schemas import QA
from mobile_harness.setup.prompts import Prompter

from .helpers import TempHomeTestCase
from .test_providers import QA_PASS, FakeProvider

CODEX_CATALOG = {
    "models": [
        {"slug": "gpt-6.1-terra", "visibility": "list", "priority": 2},
        {"slug": "gpt-6.3-astra", "visibility": "list", "priority": 0},
        {"slug": "codex-internal", "visibility": "hide", "priority": 1},
        {"slug": "gpt-6.2-sol", "priority": 1},
    ]
}
AGY_MODELS = """\
gemini-4-neon-high      Gemini 4 Neon (High)
gemini-4-neon-medium    Gemini 4 Neon (Medium)

gemini-3.8-flash-low    Gemini 3.8 Flash (Low)
"""
USAGE = {
    "command": {
        "name": "usage",
        "data": {
            "groups": [
                {
                    "name": "Gemini Pro",
                    "quotas": [
                        {
                            "id": "pro-weekly",
                            "window": "weekly",
                            "remaining_fraction": 0.4,
                            "reset_time": "2026-12-14T11:09:13Z",
                        },
                        {
                            "id": "pro-5h",
                            "window": "5h",
                            "remaining_fraction": 0,
                            "reset_time": "2026-12-12T15:00:00Z",
                        },
                    ],
                },
                {
                    "name": "Gemini Flash",
                    "quotas": [
                        {
                            "id": "flash-5h",
                            "window": "5h",
                            "remaining_fraction": 0.9,
                            "reset_time": "2026-12-12T14:00:00Z",
                        }
                    ],
                },
                {
                    "name": "Neon",
                    "models": ["gemini-4-neon"],
                    "quotas": [{"window": "5h", "remainingPercent": 0, "resetTime": "bad"}],
                },
            ]
        },
    }
}


class ListTests(TempHomeTestCase):
    def test_codex_catalog_keeps_listed_models_by_priority(self) -> None:
        self.assertEqual(
            models.parse_codex(json.dumps(CODEX_CATALOG)),
            ["gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.1-terra"],
        )
        self.assertEqual(models.parse_codex('[{"id": "a-1"}, "b-2"]'), ["a-1", "b-2"])
        self.assertEqual(models.parse_codex("not json"), [])

    def test_agy_lines_and_json(self) -> None:
        self.assertEqual(
            models.parse_agy("Available models:\n" + AGY_MODELS),
            ["gemini-4-neon-high", "gemini-4-neon-medium", "gemini-3.8-flash-low"],
        )
        self.assertEqual(
            models.parse_agy('{"models": [{"id": "gemini-4-argon"}, {"id": "gemini-4-neon"}]}'),
            ["gemini-4-argon", "gemini-4-neon"],
        )

    def test_listed_models_are_cached(self) -> None:
        with mock.patch.object(models, "fetch", return_value=["gpt-6.2-sol"]) as fetch:
            first = models.listed("codex")
            second = models.listed("codex")
        self.assertEqual(first.models, ["gpt-6.2-sol"])
        self.assertTrue(first.known)
        self.assertEqual(second.models, ["gpt-6.2-sol"])
        self.assertEqual(fetch.call_count, 1, "the second answer came from the cache")
        with mock.patch.object(models, "fetch", return_value=None):
            kept = models.listed("codex", refresh=True)
        self.assertEqual(kept.models, ["gpt-6.2-sol"], "a CLI that cannot say keeps the cache")
        self.assertFalse(models.listed("agy").known)

    def test_claude_offers_its_aliases_without_running_anything(self) -> None:
        with mock.patch.object(models.proc, "run") as run:
            self.assertEqual(models.fetch("claude"), models.CLAUDE_ALIASES)
        run.assert_not_called()

    def test_a_real_cli_is_asked(self) -> None:
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        script = bin_dir / "codex"
        script.write_text(
            f"#!{sys.executable}\nimport sys\n"
            f"sys.stdout.write({json.dumps(CODEX_CATALOG)!r} if sys.argv[1:] == "
            "['debug', 'models'] else '')\n",
            encoding="utf-8",
        )
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        with mock.patch.dict(os.environ, {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}):
            if sys.platform == "win32":
                self.skipTest("a shebang script does not run on Windows")
            self.assertEqual(
                models.fetch("codex"), ["gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.1-terra"]
            )


class ChoiceTests(TempHomeTestCase):
    cfg: dict[str, Any] = {
        "privacy": {"allowed_providers": ["claude", "codex", "agy"]},
        "allowed_models": {"claude": ["sonnet", "opus"], "codex": ["gpt-6.2-sol"], "agy": []},
    }

    def test_resolve(self) -> None:
        choice = models.resolve(self.cfg, "opus")
        self.assertEqual(choice, models.Choice("claude", "opus", True))
        self.assertEqual(
            models.resolve(self.cfg, "codex:gpt-6.3-astra"),
            models.Choice("codex", "gpt-6.3-astra", False),
        )
        both = {**self.cfg, "allowed_models": {"claude": ["shared"], "codex": ["shared"]}}
        self.assertIn("Write it as <provider>:shared", str(models.resolve(both, "shared")))
        self.assertIn("No allowed provider", str(models.resolve(self.cfg, "nope")))
        only_claude = {**self.cfg, "privacy": {"allowed_providers": ["claude"]}}
        self.assertIn("not allowed", str(models.resolve(only_claude, "codex:gpt-6.2-sol")))
        self.assertIn("Name a model", str(models.resolve(self.cfg, "codex:")))
        offered = {"agy": ["gemini-4-neon-high"]}
        with mock.patch.object(models, "fetch", side_effect=offered.get):
            listed = models.resolve(self.cfg, "gemini-4-neon-high")
        self.assertEqual(listed, models.Choice("agy", "gemini-4-neon-high", False))

    def test_recommended_fills_only_what_is_empty(self) -> None:
        cfg: dict[str, Any] = {
            "models": {"claude": {"qa": {"S": "haiku"}}},
            "allowed_models": {"codex": ["gpt-6.2-sol"]},
        }
        with mock.patch.object(models, "fetch", return_value=["gemini-4-neon-high"]):
            models.apply_recommended(cfg, ["claude", "codex", "agy"])
        self.assertEqual(cfg["models"]["claude"]["qa"], {"S": "haiku", "M": "opus", "L": "opus"})
        self.assertEqual(cfg["models"]["claude"]["implementer"]["M"], "sonnet")
        self.assertEqual(cfg["allowed_models"]["claude"], ["haiku", "sonnet", "opus"])
        self.assertEqual(cfg["allowed_models"]["codex"], ["gpt-6.2-sol"], "kept as it was")
        self.assertEqual(cfg["allowed_models"]["agy"], ["gemini-4-neon-high"])
        lines = "\n".join(models.summary(cfg, "claude"))
        self.assertIn("qa: S haiku, M opus, L opus", lines)
        self.assertIn("planner: S sonnet, M opus, L opus", lines)

    def test_problems(self) -> None:
        self.assertEqual(models.problems(self.cfg), [])
        bad = {"allowed_models": {"gemini": ["x"], "codex": "gpt-6.2-sol"}}
        problems = models.problems(bad)
        self.assertIn("allowed_models.gemini: unknown provider", problems)
        self.assertIn("allowed_models.codex must be a list of model names", problems)

    def test_the_guard_asks_before_a_model_outside_the_list(self) -> None:
        policy = Policy(self.tmp)
        base = ["mobile-harness", "task", "model", "qa", "codex:gpt-7", "--reason", "x"]
        asked = policy.check_command(" ".join([*base, "--user-choice"]))
        self.assertEqual(asked.verdict, Verdict.ASK)
        self.assertIn("outside your allowed list", asked.reason)
        self.assertEqual(policy.check_command(" ".join(base)).verdict, Verdict.ALLOW)

    def test_pick_many(self) -> None:
        answers = iter(["9", "1, opus", ""])
        said: list[str] = []
        prompter = Prompter(ask=lambda _q: next(answers), say=said.append)
        picked = prompter.pick_many("Which?", ["haiku", "sonnet", "opus"], ["sonnet"])
        self.assertEqual(picked, ["haiku", "opus"])
        self.assertTrue(any("numbers or names" in line for line in said))
        self.assertEqual(prompter.pick_many("Again?", ["a", "b"], ["b"]), ["b"])


class QuotaTests(TempHomeTestCase):
    def test_parse_usage_reads_every_window(self) -> None:
        buckets = parse_usage(USAGE)
        self.assertEqual(
            [(b.group, b.window, b.remaining) for b in buckets],
            [
                ("Gemini Pro", "weekly", 0.4),
                ("Gemini Pro", "5h", 0.0),
                ("Gemini Flash", "5h", 0.9),
                ("Neon", "5h", 0.0),
            ],
        )
        self.assertEqual(buckets[1].reset_at, datetime(2026, 12, 12, 15, tzinfo=UTC))
        self.assertIsNone(buckets[3].reset_at)

    def test_blocking_matches_the_model_to_its_group(self) -> None:
        buckets = parse_usage(USAGE)
        empty = blocking(buckets, "gemini-3.1-pro-high")
        self.assertEqual([b.label() for b in empty], ["Gemini Pro (5h)"])
        self.assertEqual(blocking(buckets, "gemini-3.8-flash-low"), [])
        self.assertEqual([b.group for b in blocking(buckets, "gemini-4-neon-high")], ["Neon"])
        self.assertEqual(blocking(buckets, None), [], "the default model may still have quota")
        all_used = [b for b in buckets if b.empty]
        self.assertEqual(len(blocking(all_used, None)), 2)

    def test_precheck_and_a_rejected_prompt(self) -> None:
        agy = AgyProvider()
        call = AgentCall("qa", "x", self.tmp, self.tmp / "w", model="gemini-3.1-pro-high")
        with mock.patch.object(AgyProvider, "usage", return_value=parse_usage(USAGE)):
            blocked = agy.precheck(call)
        assert blocked is not None
        self.assertEqual(blocked.error, ErrorKind.USAGE_LIMIT)
        self.assertEqual(blocked.retry_at, datetime(2026, 12, 12, 15, tzinfo=UTC))
        self.assertIn("Gemini Pro (5h)", blocked.error_message)
        with mock.patch.object(AgyProvider, "usage", return_value=None):
            self.assertIsNone(agy.precheck(call), "no answer from agy: just run")
        flash = AgentCall("qa", "x", self.tmp, self.tmp / "w", model="gemini-3.8-flash-low")
        limit = AgentResult("agy", ok=False, error=ErrorKind.USAGE_LIMIT, error_message="429")
        with (
            mock.patch.object(agy_module.Provider, "run", return_value=limit),
            mock.patch.object(AgyProvider, "usage", return_value=parse_usage(USAGE)),
        ):
            out = agy.run(flash)
        self.assertEqual(out.error, ErrorKind.RATE_LIMIT)
        self.assertIn("quota left", out.error_message)

    def test_usage_command(self) -> None:
        if sys.platform == "win32":
            self.skipTest("a shebang script does not run on Windows")
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        script = bin_dir / "agy"
        script.write_text(
            f"#!{sys.executable}\nimport sys\n"
            f"sys.stdout.write({json.dumps(USAGE)!r} if sys.argv[1:] == ['usage', '--json'] "
            "else '')\n",
            encoding="utf-8",
        )
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        with mock.patch.dict(os.environ, {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}):
            buckets = AgyProvider().usage()
        self.assertEqual(len(buckets or []), 4)

    def test_run_role_skips_a_used_up_provider_without_a_turn(self) -> None:
        class QuotaFake(FakeProvider):
            def precheck(self, call: AgentCall) -> AgentResult | None:
                return AgentResult(
                    "agy",
                    ok=False,
                    error=ErrorKind.USAGE_LIMIT,
                    error_message="agy quota used up: Gemini Pro (5h).",
                    retry_at=datetime(2099, 1, 1, tzinfo=UTC),
                )

        good = AgentResult("claude", ok=True, data=QA_PASS)
        registry = {
            "agy": QuotaFake("agy", "google", []),
            "claude": FakeProvider("claude", "anthropic", [good]),
        }
        health = Health(self.tmp / "providers.json")
        ledger = Ledger(self.tmp / "usage.jsonl")
        outcome = run_role(
            "qa",
            lambda name: AgentCall("qa", "review", self.tmp, self.tmp / "w", schema=QA),
            {"roles": {"qa": {"providers": ["agy", "claude"]}}},
            registry=registry,
            health=health,
            ledger=ledger,
            log=DebugLog(self.tmp / "debug"),
            task_id="001",
        )
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.provider, "claude")
        self.assertEqual(registry["agy"].calls, [], "agy never ran")  # type: ignore[attr-defined]
        self.assertEqual(health.cooling_until("agy"), datetime(2099, 1, 1, tzinfo=UTC))
        self.assertEqual(len(ledger.runs("001")), 1, "only the real run is in the ledger")
        self.assertIn("continued on claude", outcome.explain())

    def test_a_preferred_provider_goes_first(self) -> None:
        good = AgentResult("agy", ok=True, data=QA_PASS)
        registry = {
            "codex": FakeProvider("codex", "openai", []),
            "agy": FakeProvider("agy", "google", [good]),
        }
        outcome = run_role(
            "qa",
            lambda name: AgentCall("qa", "review", self.tmp, self.tmp / "w", schema=QA),
            {"roles": {"qa": {"providers": ["codex"]}}},
            registry=registry,
            health=Health(self.tmp / "providers.json"),
            ledger=Ledger(self.tmp / "usage.jsonl"),
            log=DebugLog(self.tmp / "debug"),
            task_id="001",
            prefer="agy",
        )
        self.assertEqual(outcome.provider, "agy")
        self.assertEqual(registry["codex"].calls, [])  # type: ignore[attr-defined]

    def test_doctor_shows_the_quota(self) -> None:
        from mobile_harness import doctor

        class Fake:
            def __init__(self, buckets: Any) -> None:
                self.buckets = buckets

            def usage(self) -> Any:
                return self.buckets

        [line] = doctor.agy_quota_lines(Fake(parse_usage(USAGE)))
        self.assertIsNone(line.ok, "a used-up window is a warning")
        self.assertIn("Gemini Pro weekly 40%, 5h 0% until", line.detail)
        self.assertIn("Gemini Flash 5h 90%", line.detail)
        [line] = doctor.agy_quota_lines(Fake(parse_usage(USAGE)[2:3]))
        self.assertTrue(line.ok)
        [line] = doctor.agy_quota_lines(Fake(None))
        self.assertIn("1.5.22", line.detail)
