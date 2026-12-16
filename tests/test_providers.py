from __future__ import annotations

import json
import os
import stat
import sys
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from mobile_harness import proc
from mobile_harness.core.ledger import Ledger, Usage
from mobile_harness.debuglog import DebugLog
from mobile_harness.providers import REGISTRY
from mobile_harness.providers.agy import AgyProvider
from mobile_harness.providers.base import AgentCall, AgentResult, Provider
from mobile_harness.providers.claude import ClaudeProvider
from mobile_harness.providers.codex import CodexProvider
from mobile_harness.providers.errors import ErrorKind, classify, parse_retry_at
from mobile_harness.providers.fallback import Health, candidates
from mobile_harness.providers.runner import run_role
from mobile_harness.providers.schemas import IMPLEMENTER, PLANNER, QA, validate_json

from .helpers import TempHomeTestCase

NOW = datetime(2026, 12, 12, 10, 0, tzinfo=UTC)

QA_PASS = {"verdict": "PASS", "summary": "ok", "findings": [], "acceptance": []}


def _has_zone(name: str) -> bool:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def result(stdout: str = "", stderr: str = "", code: int = 0) -> proc.Result:
    return proc.Result(["x"], code, stdout, stderr, 1.0)


class ErrorTests(unittest.TestCase):
    def test_classify(self) -> None:
        cases = {
            "You've hit your session limit · resets 3pm (Africa/Cairo)": ErrorKind.USAGE_LIMIT,
            "You've hit your usage limit. Try again in 2 days 3 hours.": ErrorKind.USAGE_LIMIT,
            "Error: Not logged in. Run `codex login` or set CODEX_API_KEY.": ErrorKind.AUTH,
            "Invalid API key · Please run /login": ErrorKind.AUTH,
            "Credit balance is too low": ErrorKind.BILLING,
            "API Error: 529 Overloaded": ErrorKind.OVERLOADED,
            "429 Too Many Requests": ErrorKind.RATE_LIMIT,
            "There's an issue with the selected model (claude-x)": ErrorKind.MODEL_NOT_FOUND,
            "Prompt is too long": ErrorKind.CONTEXT_TOO_LONG,
            "segmentation fault": ErrorKind.UNKNOWN,
        }
        for text, kind in cases.items():
            self.assertEqual(classify(text), kind, text)

    def test_retry_in_duration(self) -> None:
        when = parse_retry_at("Try again in 2 days 3 hours 5 minutes.", NOW)
        self.assertEqual(when, NOW + timedelta(days=2, hours=3, minutes=5))
        self.assertEqual(parse_retry_at("retry in 45s", NOW), NOW + timedelta(seconds=45))

    @unittest.skipUnless(_has_zone("Africa/Cairo"), "no time zone database (Windows)")
    def test_reset_clock_time_with_zone(self) -> None:
        when = parse_retry_at("You've hit your limit · resets 3pm (Africa/Cairo)", NOW)
        self.assertEqual(when, datetime(2026, 12, 12, 13, 0, tzinfo=UTC))
        earlier = parse_retry_at("resets 9am (UTC)", NOW)
        self.assertEqual(earlier, datetime(2026, 12, 13, 9, 0, tzinfo=UTC))

    def test_reset_with_date_and_iso(self) -> None:
        when = parse_retry_at("Weekly limit reached · resets Dec 15, 4:30pm (UTC)", NOW)
        self.assertEqual(when, datetime(2026, 12, 15, 16, 30, tzinfo=UTC))
        iso = parse_retry_at("reset_at=2026-12-12T18:00:00Z", NOW)
        self.assertEqual(iso, datetime(2026, 12, 12, 18, 0, tzinfo=UTC))
        self.assertIsNone(parse_retry_at("no time here", NOW))


class SchemaTests(unittest.TestCase):
    def test_role_schemas_follow_strict_rules(self) -> None:
        def walk(node: dict[str, Any], path: str) -> None:
            if node.get("type") == "object":
                self.assertEqual(sorted(node["required"]), sorted(node["properties"]), path)
                self.assertIs(node["additionalProperties"], False, path)
                for key, sub in node["properties"].items():
                    walk(sub, f"{path}.{key}")
            if node.get("type") == "array":
                walk(node["items"], f"{path}[]")

        for name, schema in (("planner", PLANNER), ("implementer", IMPLEMENTER), ("qa", QA)):
            walk(schema, name)

    def test_validation(self) -> None:
        self.assertEqual(validate_json(QA_PASS, QA), [])
        bad = {**QA_PASS, "verdict": "MAYBE", "extra": 1}
        problems = validate_json(bad, QA)
        self.assertTrue(any("verdict" in p for p in problems))
        self.assertTrue(any("extra" in p for p in problems))
        missing = {k: v for k, v in QA_PASS.items() if k != "summary"}
        self.assertTrue(any("summary" in p for p in validate_json(missing, QA)))
        self.assertTrue(validate_json({**QA_PASS, "findings": [{"line": True}]}, QA))


class CommandTests(unittest.TestCase):
    def call(self, **kwargs: Any) -> AgentCall:
        base = {"role": "qa", "prompt": "review", "cwd": Path("."), "work_dir": Path("w")}
        return AgentCall(**{**base, **kwargs})

    def test_claude_read_only_and_writer(self) -> None:
        argv, stdin = ClaudeProvider().command(self.call(schema=QA, model="opus"), "claude")
        self.assertEqual(stdin, "review")
        self.assertIn("dontAsk", argv)
        self.assertIn("--disallowedTools=Edit,Write,MultiEdit,NotebookEdit", argv)
        self.assertIn("--json-schema", argv)
        self.assertEqual(argv[argv.index("--model") + 1], "opus")
        argv, _ = ClaudeProvider().command(self.call(write=True, resume="abc"), "claude")
        self.assertIn("acceptEdits", argv)
        self.assertEqual(argv[argv.index("--resume") + 1], "abc")
        self.assertFalse(any(a.startswith("--disallowedTools") for a in argv))

    def test_codex_sandbox_and_resume(self) -> None:
        with self.subTest("new"), _TempDir() as work:
            argv, stdin = CodexProvider().command(self.call(work_dir=work, schema=QA), "codex")
            self.assertEqual(argv[:2], ["codex", "exec"])
            self.assertEqual(argv[argv.index("--sandbox") + 1], "read-only")
            self.assertEqual(argv[-1], "-")
            self.assertEqual(stdin, "review")
            self.assertTrue((work / "codex-schema.json").exists())
        with self.subTest("resume"), _TempDir() as work:
            call = self.call(work_dir=work, write=True, resume="t-1")
            argv, _ = CodexProvider().command(call, "codex")
            self.assertEqual(argv[:3], ["codex", "exec", "resume"])
            self.assertIn('sandbox_mode="workspace-write"', argv)
            self.assertEqual(argv[-2:], ["t-1", "-"])

    def test_agy_prompt_goes_through_a_file(self) -> None:
        with _TempDir() as work:
            prompt = 'Fix "quotes" & pipes | <tags>'
            argv, stdin = AgyProvider().command(self.call(work_dir=work, prompt=prompt), "agy")
            self.assertIsNone(stdin)
            self.assertEqual((work / "agy-prompt.md").read_text(encoding="utf-8"), prompt)
            self.assertNotIn(prompt, " ".join(argv))
            self.assertEqual(argv[argv.index("--mode") + 1], "plan")

    def test_efficiency_flags_isolate_mcp_and_set_effort(self) -> None:
        argv, _ = ClaudeProvider().command(
            self.call(disable_mcp=True, effort="low", allowed_tools=("mcp__linear__list",)),
            "claude",
        )
        self.assertIn("--strict-mcp-config", argv)
        self.assertIn('{"mcpServers":{}}', argv)
        self.assertEqual(argv[argv.index("--effort") + 1], "low")
        self.assertFalse(any("mcp__linear__list" in a for a in argv))

        with _TempDir() as work:
            argv, _ = CodexProvider().command(
                self.call(work_dir=work, disable_mcp=True, effort="medium"), "codex"
            )
            self.assertIn("mcp_servers={}", argv)
            self.assertIn('model_reasoning_effort="medium"', argv)

            argv, _ = AgyProvider().command(
                self.call(work_dir=work, disable_mcp=True, effort="low"), "agy"
            )
            self.assertIn("--disable-slash-commands", argv)
            self.assertEqual(argv[argv.index("--effort") + 1], "low")


class ParseTests(unittest.TestCase):
    call = AgentCall(role="qa", prompt="p", cwd=Path("."), work_dir=Path("missing"), schema=QA)

    def test_claude_success_with_structured_output(self) -> None:
        payload = {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": "done",
            "session_id": "s1",
            "total_cost_usd": 0.12,
            "usage": {
                "input_tokens": 10,
                "output_tokens": 20,
                "cache_read_input_tokens": 300,
                "cache_creation_input_tokens": 5,
            },
            "structured_output": QA_PASS,
        }
        out = ClaudeProvider().parse(self.call, result(json.dumps(payload)))
        self.assertTrue(out.ok)
        self.assertEqual(out.data, QA_PASS)
        self.assertEqual(out.usage.billable_tokens, 35)
        self.assertEqual(out.session_id, "s1")

    def test_claude_error_is_classified(self) -> None:
        payload = {
            "type": "result",
            "subtype": "success",
            "is_error": True,
            "result": "You've hit your weekly limit · resets Dec 15, 4:30pm (UTC)",
            "terminal_reason": "api_error",
            "session_id": "s2",
        }
        out = ClaudeProvider().parse(self.call, result(json.dumps(payload), code=1))
        self.assertFalse(out.ok)
        self.assertEqual(out.error, ErrorKind.USAGE_LIMIT)
        self.assertIsNotNone(out.retry_at)

    def test_codex_events(self) -> None:
        events = [
            {"type": "thread.started", "thread_id": "th-1"},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "thinking"}},
            {
                "type": "item.completed",
                "item": {"type": "agent_message", "text": json.dumps(QA_PASS)},
            },
            {
                "type": "turn.completed",
                "usage": {"input_tokens": 1000, "cached_input_tokens": 800, "output_tokens": 50},
            },
        ]
        out = CodexProvider().parse(self.call, result("\n".join(map(json.dumps, events))))
        self.assertTrue(out.ok)
        self.assertEqual(out.session_id, "th-1")
        self.assertEqual(out.data, QA_PASS)
        self.assertEqual(out.usage.input_tokens, 200)
        self.assertEqual(out.usage.cache_read_tokens, 800)

    def test_codex_not_logged_in(self) -> None:
        stderr = "Error: Not logged in. Run `codex login` or set CODEX_API_KEY."
        out = CodexProvider().parse(self.call, result("", stderr, code=1))
        self.assertEqual(out.error, ErrorKind.AUTH)

    def test_codex_turn_failed(self) -> None:
        events = [
            {"type": "thread.started", "thread_id": "th-2"},
            {
                "type": "turn.failed",
                "error": {"message": "You've hit your usage limit. Try again in 3 hours."},
            },
        ]
        out = CodexProvider().parse(self.call, result("\n".join(map(json.dumps, events)), code=1))
        self.assertEqual(out.error, ErrorKind.USAGE_LIMIT)
        self.assertEqual(out.session_id, "th-2")

    def test_agy_shapes(self) -> None:
        ok = {
            "conversation_id": "c1",
            "status": "success",
            "response": json.dumps(QA_PASS),
            "usage": {"input_tokens": 100, "output_tokens": 7, "cached_tokens": 40},
        }
        out = AgyProvider().parse(self.call, result(json.dumps(ok)))
        self.assertTrue(out.ok)
        self.assertEqual(out.data, QA_PASS)
        self.assertEqual((out.usage.input_tokens, out.usage.cache_read_tokens), (60, 40))
        failed = {"status": "error", "error": {"message": "Quota exceeded for this model"}}
        out = AgyProvider().parse(self.call, result(json.dumps(failed), code=1))
        self.assertEqual(out.error, ErrorKind.USAGE_LIMIT)

    def test_json_inside_a_fence(self) -> None:
        text = "Here you go:\n```json\n" + json.dumps(QA_PASS) + "\n```"
        self.assertEqual(Provider.parse_json_text(text), QA_PASS)


@unittest.skipIf(sys.platform == "win32", "uses a POSIX script as a fake CLI")
class RunTests(TempHomeTestCase):
    def fake_cli(self, name: str, stdout: str, code: int = 0) -> None:
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir(exist_ok=True)
        script = bin_dir / name
        script.write_text(
            f"#!{sys.executable}\nimport sys\nsys.stdin.read()\n"
            f"sys.stdout.write({stdout!r})\nsys.exit({code})\n"
        )
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        self._old_path = os.environ["PATH"]
        os.environ["PATH"] = f"{bin_dir}{os.pathsep}{self._old_path}"
        self.addCleanup(lambda: os.environ.__setitem__("PATH", self._old_path))

    def call(self) -> AgentCall:
        return AgentCall("qa", "review", self.tmp, self.tmp / "work", schema=QA)

    def test_bad_structured_output_fails_closed(self) -> None:
        payload = {"is_error": False, "result": "x", "structured_output": {"verdict": "PASS"}}
        self.fake_cli("claude", json.dumps(payload))
        out = ClaudeProvider().run(self.call())
        self.assertFalse(out.ok)
        self.assertEqual(out.error, ErrorKind.BAD_OUTPUT)

    def test_good_run(self) -> None:
        payload = {"is_error": False, "result": "x", "structured_output": QA_PASS}
        self.fake_cli("claude", json.dumps(payload))
        out = ClaudeProvider().run(self.call())
        self.assertTrue(out.ok, out.error_message)

    def test_missing_cli(self) -> None:
        class Missing(ClaudeProvider):
            binary = "mobile-harness-missing-cli"

        out = Missing().run(self.call())
        self.assertEqual(out.error, ErrorKind.NOT_INSTALLED)


class FakeProvider(Provider):
    def __init__(self, name: str, vendor: str, results: list[AgentResult]) -> None:
        self.name = name  # type: ignore[misc]
        self.vendor = vendor  # type: ignore[misc]
        self.binary = name  # type: ignore[misc]
        self.results = results
        self.calls: list[AgentCall] = []

    def executable(self) -> str | None:
        return self.name

    def command(self, call: AgentCall, exe: str) -> tuple[list[str], str | None]:
        raise NotImplementedError

    def parse(self, call: AgentCall, result: proc.Result) -> AgentResult:
        raise NotImplementedError

    def run(self, call: AgentCall) -> AgentResult:
        self.calls.append(call)
        return self.results.pop(0)


class FallbackTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.health = Health(self.tmp / "providers.json")
        self.cfg = {
            "roles": {"qa": {"providers": ["codex", "claude", "agy"]}},
            "privacy": {"allowed_providers": ["codex", "claude", "agy"]},
        }

    def registry(self, **results: list[AgentResult]) -> dict[str, Provider]:
        vendors = {"claude": "anthropic", "codex": "openai", "agy": "google"}
        return {name: FakeProvider(name, vendors[name], results.get(name, [])) for name in vendors}

    def test_health_cooldown_and_flapping(self) -> None:
        until = self.health.mark_failure("claude", ErrorKind.RATE_LIMIT, now=NOW)
        self.assertEqual(until, NOW + timedelta(minutes=2))
        self.health.mark_failure("claude", ErrorKind.RATE_LIMIT, now=NOW + timedelta(seconds=10))
        flapping = self.health.mark_failure(
            "claude", ErrorKind.RATE_LIMIT, now=NOW + timedelta(seconds=20)
        )
        self.assertGreaterEqual(flapping, NOW + timedelta(minutes=15))
        self.health.mark_success("claude")
        self.assertIsNone(self.health.cooling_until("claude"))

    def test_candidates_respect_privacy_cooldown_and_vendor(self) -> None:
        registry = self.registry()
        cfg = {**self.cfg, "privacy": {"allowed_providers": ["codex", "claude"]}}
        order, notes = candidates("qa", cfg, registry, self.health)
        self.assertEqual(order, ["codex", "claude"])
        self.assertTrue(any("agy" in n for n in notes))
        order, _ = candidates("qa", self.cfg, registry, self.health, author_vendor="openai")
        self.assertEqual(order, ["claude", "agy", "codex"])
        self.health.mark_failure("claude", ErrorKind.USAGE_LIMIT)
        order, notes = candidates("qa", self.cfg, registry, self.health)
        self.assertNotIn("claude", order)
        self.assertTrue(any("resting until" in n for n in notes))

    def run_qa(self, registry: dict[str, Provider], author_vendor: str | None = None) -> Any:
        return run_role(
            "qa",
            lambda name: AgentCall("qa", "review", self.tmp, self.tmp / "w", schema=QA),
            self.cfg,
            registry=registry,
            health=self.health,
            ledger=Ledger(self.tmp / "usage.jsonl"),
            log=DebugLog(self.tmp / "debug"),
            task_id="001",
            author_vendor=author_vendor,
        )

    def test_limit_moves_to_the_next_provider(self) -> None:
        limit = AgentResult("codex", ok=False, error=ErrorKind.USAGE_LIMIT, error_message="limit")
        good = AgentResult("claude", ok=True, data=QA_PASS, usage=Usage(10, 5))
        outcome = self.run_qa(self.registry(codex=[limit], claude=[good]))
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.provider, "claude")
        self.assertIn("continued on claude", outcome.explain())
        self.assertIsNotNone(self.health.cooling_until("codex"))
        self.assertEqual(len(Ledger(self.tmp / "usage.jsonl").runs("001")), 2)

    def test_unknown_error_stops_instead_of_hiding_it(self) -> None:
        crash = AgentResult("codex", ok=False, error=ErrorKind.UNKNOWN, error_message="boom")
        registry = self.registry(codex=[crash])
        outcome = self.run_qa(registry)
        self.assertFalse(outcome.ok)
        self.assertEqual(registry["claude"].calls, [])  # type: ignore[attr-defined]

    def test_bad_output_gets_one_retry_in_the_same_session(self) -> None:
        bad = AgentResult(
            "codex", ok=False, error=ErrorKind.BAD_OUTPUT, error_message="x", session_id="s"
        )
        good = AgentResult("codex", ok=True, data=QA_PASS)
        registry = self.registry(codex=[bad, good])
        outcome = self.run_qa(registry)
        self.assertTrue(outcome.ok)
        retry_call = registry["codex"].calls[1]  # type: ignore[attr-defined]
        self.assertEqual(retry_call.resume, "s")
        self.assertIn("did not match", retry_call.prompt)

    def test_same_vendor_review_is_flagged(self) -> None:
        good = AgentResult("codex", ok=True, data=QA_PASS)
        registry = self.registry(codex=[good])
        cfg_only_codex = {"roles": {"qa": {"providers": ["codex"]}}}
        self.cfg = cfg_only_codex
        outcome = self.run_qa(registry, author_vendor="openai")
        self.assertTrue(outcome.same_vendor_review)


class RegistryTests(unittest.TestCase):
    def test_vendors(self) -> None:
        self.assertEqual(
            {name: p.vendor for name, p in REGISTRY.items()},
            {"claude": "anthropic", "codex": "openai", "agy": "google"},
        )


class _TempDir:
    def __enter__(self) -> Path:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        return Path(self._tmp.name)

    def __exit__(self, *exc: object) -> None:
        self._tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
