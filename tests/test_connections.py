from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import threading
import unittest
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock

from mobile_harness import cli, config, credstore, mcp
from mobile_harness.config.schema import DEFAULT_GLOBAL, deep_merge
from mobile_harness.guard.policy import Policy, Verdict
from mobile_harness.mcp import client, connections
from mobile_harness.mcp.bridge import Bridge, sse_events
from mobile_harness.mcp.connections import Connection

from .helpers import TempHomeTestCase, make_repo

ZOHO_KEY = "9de168bbecc1234567890abcdef6318b"
ZOHO_URL = f"https://zoho-sprints-server-1.zohomcp.com/mcp/{ZOHO_KEY}/message"
GH_TOKEN_VALUE = "ghp_" + "a1B2c3D4e5" * 4


class FakeStore:
    """The credential store, in memory."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    def patch(self) -> contextlib.ExitStack:
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(credstore, "backend", return_value="keychain"))
        stack.enter_context(mock.patch.object(credstore, "put", side_effect=self.put))
        stack.enter_context(mock.patch.object(credstore, "get", side_effect=self.data.get))
        stack.enter_context(mock.patch.object(credstore, "delete", side_effect=self.delete))
        return stack

    def put(self, name: str, value: str) -> None:
        self.data[name] = value

    def delete(self, name: str) -> bool:
        return self.data.pop(name, None) is not None


# ---- the credential store -----------------------------------------------------------------


class CredstoreTests(unittest.TestCase):
    def test_values_survive_any_text(self) -> None:
        for value in ("plain", "line one\nline two", "عربي ✓", "x" * 500):
            self.assertEqual(credstore._decode(credstore._encode(value)), value)
        self.assertEqual(credstore._decode("written by another tool\n"), "written by another tool")

    def test_keychain_gets_the_value_through_stdin(self) -> None:
        saved: dict[str, str] = {}
        calls: list[tuple[list[str], str | None]] = []

        def run(args: list[str], **kwargs: Any) -> Any:
            calls.append((args, kwargs.get("input_text")))
            if args[:2] == ["security", "-i"]:
                saved["value"] = kwargs["input_text"].split("-w '")[1].split("'")[0]
                return mock.Mock(ok=True, stdout="", stderr="")
            return mock.Mock(ok="value" in saved, stdout=saved.get("value", ""), stderr="")

        with (
            mock.patch.object(credstore, "backend", return_value="keychain"),
            mock.patch.object(credstore.proc, "run", side_effect=run),
        ):
            credstore.put("zoho/url", ZOHO_URL)
            self.assertEqual(credstore.get("zoho/url"), ZOHO_URL)
        argv_text = " ".join(" ".join(args) for args, _ in calls)
        self.assertNotIn(ZOHO_KEY, argv_text, "never on a command line")
        self.assertIn("-s 'mobile-harness' -a 'zoho/url'", calls[0][1] or "")
        self.assertEqual(calls[1][0][:2], ["security", "find-generic-password"])

    def test_secret_service_reads_stdin_too(self) -> None:
        stored: dict[str, str] = {}

        def run(args: list[str], **kwargs: Any) -> Any:
            if args[1] == "store":
                stored["v"] = kwargs["input_text"]
                return mock.Mock(ok=True, stdout="", stderr="")
            return mock.Mock(ok=True, stdout=stored.get("v", ""), stderr="")

        with (
            mock.patch.object(credstore, "backend", return_value="secret-service"),
            mock.patch.object(credstore.proc, "run", side_effect=run) as fake,
        ):
            credstore.put("figma/header/Authorization", "Bearer figd_1234567890")
            self.assertEqual(credstore.get("figma/header/Authorization"), "Bearer figd_1234567890")
        self.assertNotIn("figd_1234567890", " ".join(fake.call_args_list[0].args[0]))

    def test_no_store_and_bad_names(self) -> None:
        with mock.patch.object(credstore, "backend", return_value=""):
            with self.assertRaises(credstore.StoreError):
                credstore.put("x", "y")
            self.assertIsNone(credstore.get("x"))
        with self.assertRaises(credstore.StoreError):
            credstore.get("bad name with spaces")
        with self.assertRaises(credstore.StoreError):
            credstore.put("x'; rm -rf ~", "y")

    @unittest.skipUnless(credstore.backend() in ("keychain", "windows"), "no store to test")
    def test_real_store_round_trip(self) -> None:
        name = f"test/{uuid.uuid4().hex[:12]}"
        try:
            credstore.put(name, "a secret ✓ with\nlines")
        except credstore.StoreError as exc:
            self.skipTest(f"the store cannot be used here: {exc}")
        try:
            self.assertEqual(credstore.get(name), "a secret ✓ with\nlines")
            credstore.put(name, "replaced")
            self.assertEqual(credstore.get(name), "replaced")
        finally:
            self.assertTrue(credstore.delete(name))
        self.assertIsNone(credstore.get(name))


# ---- finding and importing ----------------------------------------------------------------


class DiscoverTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.home = self.tmp / "user"
        self.root = make_repo(self.tmp / "app")
        (self.home / ".codex").mkdir(parents=True)
        (self.home / ".gemini" / "config").mkdir(parents=True)
        claude = {
            "mcpServers": {
                "notion": {"type": "http", "url": "https://mcp.notion.com/mcp"},
                "linear-server": {"type": "http", "url": "https://mcp.linear.app/mcp"},
                "github": {
                    "command": "npx",
                    "args": ["-y", "@modelcontextprotocol/server-github"],
                    "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": GH_TOKEN_VALUE},
                },
                "XcodeBuildMCP": {"command": "npx", "args": ["-y", "xcodebuildmcp@latest"]},
                "helper": {"type": "http", "url": "https://x.example/mcp", "headersHelper": "a"},
            },
            "projects": {
                str(self.root): {
                    "mcpServers": {"local-only": {"command": "node", "args": ["s.js"]}}
                }
            },
        }
        (self.home / ".claude.json").write_text(json.dumps(claude), encoding="utf-8")
        (self.home / ".codex" / "config.toml").write_text(
            "[mcp_servers.zoho]\n"
            'command = "npx"\n'
            f'args = ["mcp-remote", "{ZOHO_URL}", "--transport", "http-only"]\n\n'
            "[mcp_servers.off]\n"
            'command = "x"\n'
            "enabled = false\n\n"
            "[mcp_servers.api]\n"
            'url = "https://api.example.com/mcp"\n'
            'bearer_token_env_var = "API_TOKEN"\n\n'
            "[mcp_servers.missing]\n"
            'url = "https://other.example.com/mcp"\n'
            'bearer_token_env_var = "NOPE_NOT_SET"\n',
            encoding="utf-8",
        )
        agy = {
            "mcpServers": {
                "notion": {"type": "http", "url": "https://mcp.notion.com/mcp"},
                "figma": {
                    "serverUrl": "https://mcp.figma.com/mcp",
                    "headers": {"Authorization": "Bearer figd_abcdef1234567890"},
                },
                "old": {"type": "sse", "url": "https://old.example.com/sse"},
            }
        }
        (self.home / ".gemini" / "config" / "mcp_config.json").write_text(
            json.dumps(agy), encoding="utf-8"
        )
        self.environ = {"API_TOKEN": "tok-1234567890abcdef"}

    def discover(self) -> dict[str, connections.Found]:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
            os.environ.pop("CODEX_HOME", None)
            found = connections.discover(self.home, self.root, self.environ)
        return {f.conn.name: f for f in found}

    def test_servers_from_all_three_clis(self) -> None:
        found = self.discover()
        self.assertEqual(found["notion"].where, ["claude", "agy"], "the same server once")
        self.assertEqual(found["notion"].secrets, {}, "OAuth: each CLI signs in itself")
        self.assertEqual(found["local-only"].where, ["claude (this project)"])
        github = found["github"]
        self.assertEqual(list(github.secrets), ["env/GITHUB_PERSONAL_ACCESS_TOKEN"])
        zoho = found["zoho"]
        self.assertEqual((zoho.conn.transport, zoho.conn.url), ("http", ZOHO_URL))
        self.assertEqual(list(zoho.secrets), ["url"])
        self.assertIn("mcp-remote", zoho.notes[0])
        api = found["api"]
        self.assertEqual(dict(api.conn.headers), {"Authorization": "Bearer tok-1234567890abcdef"})
        self.assertEqual(list(api.secrets), ["header/Authorization"])
        self.assertEqual(list(found["figma"].secrets), ["header/Authorization"])

    def test_what_cannot_be_imported_says_why(self) -> None:
        found = self.discover()
        self.assertIn("turned off in codex", found["off"].problem)
        self.assertIn("${NOPE_NOT_SET}", found["missing"].problem)
        self.assertIn("SSE", found["old"].problem)
        self.assertIn("catalog", found["XcodeBuildMCP"].problem)
        self.assertIn("mobile-harness mcp add linear", found["linear-server"].problem)
        self.assertIn("helper command", found["helper"].problem)

    def test_secrets_are_never_shown(self) -> None:
        for item in self.discover().values():
            text = item.shown()
            for secret in (ZOHO_KEY, GH_TOKEN_VALUE, "figd_abcdef", "tok-1234567890"):
                self.assertNotIn(secret, text, item.conn.name)
        self.assertEqual(
            self.discover()["zoho"].shown(), "a remote server whose URL is kept secret"
        )

    def test_codex_home(self) -> None:
        other = self.tmp / "codex-home"
        other.mkdir()
        (other / "config.toml").write_text('[mcp_servers.elsewhere]\ncommand = "y"\n', "utf-8")
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(other)}):
            found = {f.conn.name for f in connections.discover(self.home, None, {})}
        self.assertIn("elsewhere", found)
        self.assertNotIn("zoho", found)

    def test_import_keeps_references_and_resolves_them(self) -> None:
        store = FakeStore()
        with store.patch():
            conn = connections.save_secrets(self.discover()["zoho"])
            self.assertEqual(conn.url, "secret:zoho/url")
            self.assertEqual(store.data, {"zoho/url": ZOHO_URL})
            again = connections.from_cfg("zoho", conn.to_cfg())
            self.assertEqual(again, conn)
            self.assertTrue(again.needs_launcher)
            self.assertEqual(connections.resolve(again).url, ZOHO_URL)
            store.data.clear()
            with self.assertRaises(connections.MissingValue) as caught:
                connections.resolve(again)
        self.assertIn("mobile-harness connections secret zoho/url", str(caught.exception))
        self.assertNotIn(ZOHO_KEY, json.dumps(conn.to_cfg()))


class EntryTests(unittest.TestCase):
    def test_what_each_cli_gets(self) -> None:
        launched = Connection("zoho", "http", url="secret:zoho/url").server()
        self.assertEqual(
            launched.entry("claude"), {"command": "mobile-harness", "args": ["mcp", "run", "zoho"]}
        )
        remote = Connection(
            "docs", "http", url="https://docs.example.com/mcp", headers=(("X-Team", "mobile"),)
        ).server()
        self.assertEqual(
            remote.entry("claude"),
            {
                "type": "http",
                "url": "https://docs.example.com/mcp",
                "headers": {"X-Team": "mobile"},
            },
        )
        self.assertEqual(remote.entry("codex")["http_headers"], {"X-Team": "mobile"})
        self.assertEqual(remote.entry("agy")["serverUrl"], "https://docs.example.com/mcp")
        local = Connection("local", "stdio", command="node", args=("s.js",), env=(("MODE", "dev"),))
        self.assertEqual(
            local.server().entry("agy"),
            {"command": "node", "args": ["s.js"], "env": {"MODE": "dev"}},
        )
        self.assertTrue(Connection("e", "stdio", command="x", env=(("T", "env:T"),)).needs_launcher)

    def test_secret_detection(self) -> None:
        self.assertTrue(connections.secret_url(ZOHO_URL))
        self.assertTrue(connections.secret_url("https://a.example/mcp?api_key=1"))
        self.assertTrue(connections.secret_url("https://user:pass@a.example/mcp"))
        self.assertFalse(connections.secret_url("https://mcp.linear.app/mcp"))
        found = connections.secret_fields(
            Connection(
                "x",
                "stdio",
                command="tool",
                args=("--token", "abc", "--api-key=xyz", "--port", "8080"),
                env=(("MODE", "dev"), ("SLACK_BOT_TOKEN", "xoxb-1")),
            )
        )
        self.assertEqual(set(found), {"arg/1", "arg/2", "env/SLACK_BOT_TOKEN"})


# ---- the bridge ---------------------------------------------------------------------------


class FakeRemote(BaseHTTPRequestHandler):
    """A tiny Streamable HTTP MCP server that needs a key in the path and a bearer token."""

    state: dict[str, Any] = {}

    def log_message(self, *args: Any) -> None:
        pass

    def _allowed(self) -> bool:
        if self.path != f"/mcp/{ZOHO_KEY}/message" or self.headers.get("Authorization") != (
            "Bearer tok"
        ):
            self.send_response(401)
            self.end_headers()
            return False
        return True

    def do_DELETE(self) -> None:  # noqa: N802
        self.state["deleted"] = self.headers.get("Mcp-Session-Id")
        self.send_response(200)
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        # Read the request before answering: Windows aborts a connection whose request was
        # not read (WinError 10053), and the client then never sees the status.
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if not self._allowed():
            return
        body = json.loads(raw)
        method = body.get("method")
        state = self.state
        if method == "initialize":
            state["sessions"] = state.get("sessions", 0) + 1
            state["session"] = f"s{state['sessions']}"
            self._json(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "protocolVersion": "2025-06-18",
                        "serverInfo": {"name": "fake", "version": "1"},
                        "capabilities": {"tools": {}},
                    },
                },
                {"Mcp-Session-Id": state["session"]},
            )
            return
        if self.headers.get("Mcp-Session-Id") != state.get("session"):
            self.send_response(404)
            self.end_headers()
            return
        state.setdefault("versions", []).append(self.headers.get("MCP-Protocol-Version"))
        if "id" not in body:
            self.send_response(202)
            self.end_headers()
            return
        if method == "tools/list":
            if state.pop("forget_once", False):
                state["session"] = "gone"
                self.send_response(404)
                self.end_headers()
                return
            events = [
                {"jsonrpc": "2.0", "method": "notifications/message", "params": {"data": "hi"}},
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {"tools": [{"name": "get_items"}, {"name": "create_item"}]},
                },
            ]
            payload = "".join(f"event: message\ndata: {json.dumps(e)}\n\n" for e in events)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(payload.encode())))
            self.end_headers()
            self.wfile.write(payload.encode())
            return
        self._json({"jsonrpc": "2.0", "id": body["id"], "result": {"echo": body.get("params")}})

    def _json(self, data: dict[str, Any], headers: dict[str, str] | None = None) -> None:
        payload = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(payload)


def message(request_id: int | None, method: str, params: dict[str, Any] | None = None) -> bytes:
    data: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if request_id is not None:
        data["id"] = request_id
    if params is not None:
        data["params"] = params
    return json.dumps(data).encode() + b"\n"


class BridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeRemote.state = {}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeRemote)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{port}/mcp/{ZOHO_KEY}/message"

    def run_bridge(
        self, lines: list[bytes], url: str = "", token: str = "tok"
    ) -> list[dict[str, Any]]:
        out = io.BytesIO()
        no_proxy = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        bridge = Bridge(
            "zoho",
            url or self.url,
            {"Authorization": f"Bearer {token}"},
            out,
            timeout=10,
            opener=no_proxy,
        )
        self.assertEqual(bridge.run(lines), 0)
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def handshake(self) -> list[bytes]:
        return [
            message(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}}),
            message(None, "notifications/initialized"),
        ]

    def test_json_and_event_stream_answers(self) -> None:
        answers = self.run_bridge(
            [
                *self.handshake(),
                message(2, "tools/list"),
                message(3, "tools/call", {"name": "get_items"}),
            ]
        )
        by_id = {a.get("id"): a for a in answers if "id" in a}
        self.assertEqual(by_id[1]["result"]["serverInfo"]["name"], "fake")
        self.assertEqual(
            [t["name"] for t in by_id[2]["result"]["tools"]], ["get_items", "create_item"]
        )
        self.assertEqual(by_id[3]["result"]["echo"], {"name": "get_items"})
        self.assertTrue(any(a.get("method") == "notifications/message" for a in answers))
        self.assertEqual(set(FakeRemote.state["versions"]), {"2025-06-18"})
        self.assertEqual(FakeRemote.state["deleted"], "s1", "the session ends with the bridge")

    def test_an_expired_session_is_started_again(self) -> None:
        FakeRemote.state["forget_once"] = True
        answers = self.run_bridge([*self.handshake(), message(2, "tools/list")])
        tools = next(a for a in answers if a.get("id") == 2)
        self.assertIn("result", tools)
        self.assertEqual(FakeRemote.state["sessions"], 2)

    def test_errors_answer_the_request_without_the_secret(self) -> None:
        answers = self.run_bridge([*self.handshake(), message(2, "tools/list")], token="wrong")
        for answer in answers:
            self.assertIn("HTTP 401", answer["error"]["message"])
            self.assertNotIn(ZOHO_KEY, json.dumps(answer))
        closed = self.url.replace(str(self.server.server_address[1]), "9")
        answers = self.run_bridge(self.handshake()[:1], url=closed)
        self.assertIn("could not reach the server", answers[0]["error"]["message"])
        self.assertNotIn(ZOHO_KEY, json.dumps(answers))

    def test_sse_parsing(self) -> None:
        stream = [b": comment\n", b"event: message\n", b'data: {"a":\n', b"data: 1}\n", b"\n"]
        self.assertEqual(list(sse_events(stream)), ['{"a":\n1}'])

    def test_the_launcher_end_to_end(self) -> None:
        home = Path(self.server_home())
        env = {
            **os.environ,
            "MOBILE_HARNESS_HOME": str(home),
            "MH_TEST_URL": self.url,
            "MH_TEST_AUTH": "Bearer tok",
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
            "PYTHONPATH": os.pathsep.join(p for p in sys.path if p),
        }
        argv = [sys.executable, "-m", "mobile_harness", "mcp", "run", "remote"]
        result = client.probe(argv, env=env, timeout=60)
        self.assertTrue(result.ok, result.problem)
        self.assertEqual(result.server, "fake 1")
        self.assertEqual(result.tools, ["get_items", "create_item"])
        missing = client.probe(argv[:-1] + ["nobody"], env=env, timeout=30)
        self.assertFalse(missing.ok)
        self.assertIn("no connection named nobody", missing.problem)

    def server_home(self) -> str:
        import tempfile

        home = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(home, ignore_errors=True))
        cfg = deep_merge(
            DEFAULT_GLOBAL,
            {
                "connections": {
                    "remote": {
                        "transport": "http",
                        "url": "env:MH_TEST_URL",
                        "headers": {"Authorization": "env:MH_TEST_AUTH"},
                    }
                }
            },
        )
        config.save_global(cfg, Path(home) / "config.toml")
        return home


class LaunchTests(TempHomeTestCase):
    def test_a_local_server_gets_its_secret_in_its_environment(self) -> None:
        cfg = {
            "connections": {
                "github": {
                    "command": "npx",
                    "args": ["-y", "server-github"],
                    "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": "secret:github/env/TOKEN"},
                }
            }
        }
        store = FakeStore()
        store.data["github/env/TOKEN"] = GH_TOKEN_VALUE
        with (
            store.patch(),
            mock.patch.object(os, "execvpe", create=True) as execvpe,
            mock.patch.object(connections.os, "name", "posix"),
        ):
            connections.launch("github", cfg)
        command, argv, env = execvpe.call_args.args
        self.assertEqual(argv[1:], ["-y", "server-github"])
        self.assertEqual(env["GITHUB_PERSONAL_ACCESS_TOKEN"], GH_TOKEN_VALUE)
        self.assertNotIn(GH_TOKEN_VALUE, " ".join(argv))

    def test_a_missing_secret_stops_with_a_fix(self) -> None:
        cfg = {"connections": {"zoho": {"transport": "http", "url": "secret:zoho/url"}}}
        err = io.StringIO()
        with FakeStore().patch(), contextlib.redirect_stderr(err):
            self.assertEqual(connections.launch("zoho", cfg), 1)
        self.assertIn("mobile-harness connections secret zoho/url", err.getvalue())


# ---- the guard ----------------------------------------------------------------------------


class GuardTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")
        self.cfg = {"connections": {"zoho": {"transport": "http", "url": "secret:zoho/url"}}}

    def policy(self, role: str = "lead") -> Policy:
        return Policy(self.root, self.cfg, role)

    def test_your_servers_only_read_freely(self) -> None:
        self.assertEqual(self.policy().check_mcp("mcp__zoho__get_items").verdict, Verdict.ALLOW)
        move = self.policy().check_mcp("mcp__zoho__move_item")
        self.assertEqual(move.verdict, Verdict.ASK)
        self.assertIn("your connection", move.reason)
        self.assertEqual(self.policy().check_mcp("mcp_zoho_create_task").verdict, Verdict.ASK)
        planner = self.policy("planner").check_mcp("mcp__zoho__update_item")
        self.assertEqual(planner.verdict, Verdict.DENY)
        self.assertEqual(
            self.policy("planner").check_mcp("mcp__zoho__list_sprints").verdict, Verdict.ALLOW
        )

    def test_secrets_stay_with_the_user(self) -> None:
        policy = self.policy()
        for command in (
            "mobile-harness mcp run zoho",
            "mh connections add x --url -",
            "mh connections import --yes",
            "mobile-harness connections secret zoho/url",
            "mh connections remove zoho",
            "cat ~/.claude.json",
            "cat ~/.codex/config.toml",
            "cat ~/.gemini/config/mcp_config.json",
            "cat /proc/1234/environ",
            "ps eww",
            "ps -E",
        ):
            self.assertEqual(policy.check_command(command).verdict, Verdict.DENY, command)
        for command in ("mh connections list", "mh connections check", "ps aux", "ps -ef"):
            self.assertEqual(policy.check_command(command).verdict, Verdict.ALLOW, command)


# ---- the commands -------------------------------------------------------------------------


class CliTests(DiscoverTests):
    def setUp(self) -> None:
        super().setUp()
        self.cwd = os.getcwd()
        os.chdir(self.root)
        self.store = FakeStore()
        self._store = self.store.patch()
        self._store.__enter__()
        home = str(self.home)
        self._env = mock.patch.dict(
            os.environ,
            {"HOME": home, "USERPROFILE": home, "API_TOKEN": self.environ["API_TOKEN"]},
        )
        self._env.start()
        for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME"):
            os.environ.pop(name, None)

    def tearDown(self) -> None:
        self._env.stop()
        self._store.__exit__(None, None, None)
        os.chdir(self.cwd)  # Windows cannot delete the current folder
        super().tearDown()

    def run_cli(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch("sys.stdin", io.StringIO("")):
            code = cli.main(list(args))
        return code, out.getvalue()

    def test_import_add_to_a_project_and_remove(self) -> None:
        code, text = self.run_cli("connections", "import", "zoho", "github")
        self.assertEqual(code, 1, "no terminal and no --yes")
        self.assertIn("Add --yes", text)
        code, text = self.run_cli("connections", "import", "zoho", "github", "--yes")
        self.assertEqual(code, 0, text)
        self.assertIn("✓ Imported: github, zoho", text)
        self.assertIn("still keep their own copy", text)
        for secret in (ZOHO_KEY, GH_TOKEN_VALUE):
            self.assertNotIn(secret, text)
            self.assertNotIn(secret, (self.tmp / "home" / "config.toml").read_text("utf-8"))
        self.assertEqual(self.store.data["zoho/url"], ZOHO_URL)
        code, text = self.run_cli("connections", "list")
        self.assertIn("secrets in the macOS keychain: 1 of 1", text)
        code, text = self.run_cli("mcp", "add", "zoho", "--yes")
        self.assertEqual(code, 0, text)
        entry = json.loads((self.root / ".mcp.json").read_text("utf-8"))["mcpServers"]["zoho"]
        self.assertEqual(entry, {"command": "mobile-harness", "args": ["mcp", "run", "zoho"]})
        self.assertIn(
            'args = ["mcp", "run", "zoho"]', (self.root / ".codex/config.toml").read_text("utf-8")
        )
        code, text = self.run_cli("connections", "remove", "zoho")
        self.assertEqual(code, 1)
        self.assertIn("mobile-harness mcp remove zoho", text)
        self.run_cli("mcp", "remove", "zoho", "--yes")
        code, text = self.run_cli("connections", "remove", "zoho")
        self.assertEqual(code, 0, text)
        self.assertNotIn("zoho/url", self.store.data)

    def test_add_your_own(self) -> None:
        code, text = self.run_cli(
            "connections", "add", "api", "--url", "https://api.example.com/mcp",
            "--header", "X-Api-Key: k-1234567890",
        )  # fmt: skip
        self.assertEqual(code, 0, text)
        saved = config.load_global()["connections"]["api"]
        self.assertEqual(saved["headers"], {"X-Api-Key": "secret:api/header/X-Api-Key"})
        self.assertEqual(self.store.data["api/header/X-Api-Key"], "k-1234567890")
        code, text = self.run_cli("connections", "add", "local", "--run", "node server.js")
        self.assertEqual(code, 0, text)
        self.assertEqual(config.load_global()["connections"]["local"]["args"], ["server.js"])
        code, text = self.run_cli("connections", "add", "hidden", "--url", "-")
        self.assertEqual(code, 1)
        self.assertIn("own terminal", text)
        code, text = self.run_cli("connections", "add", "MobileBuildMCP", "--run", "x")
        self.assertEqual(code, 1)
        self.assertIn("is taken", text)

    def test_check(self) -> None:
        self.run_cli("connections", "import", "zoho", "notion", "--yes")
        with mock.patch.object(
            client, "probe", return_value=client.Probe(True, "zoho 2", ["get_items", "create_item"])
        ) as probe:
            code, text = self.run_cli("connections", "check")
        self.assertEqual(code, 0, text)
        self.assertIn("✓ zoho: zoho 2 answers with 2 tools (1 only read", text)
        self.assertIn("⚠ notion: signs in through each CLI", text)
        self.assertEqual(probe.call_args.args[0][-3:], ["mcp", "run", "zoho"])
        self.store.data.clear()
        code, text = self.run_cli("connections", "check", "zoho")
        self.assertEqual(code, 1)
        self.assertIn("fix: mobile-harness connections secret zoho/url", text)

    def test_doctor_lines(self) -> None:
        from mobile_harness import doctor

        self.run_cli("connections", "import", "zoho", "--yes")
        self.run_cli("mcp", "add", "zoho", "--yes")
        self.store.data.clear()
        with mock.patch("shutil.which", return_value="/usr/local/bin/mobile-harness"):
            lines = doctor.connection_checks(config.load_global())
            project = mcp.connection_lines("zoho")
        self.assertFalse(lines[0].ok)
        self.assertEqual(lines[0].fix, "mobile-harness connections secret zoho/url")
        self.assertEqual(project[0][2], "mobile-harness connections secret zoho/url")
        cfg = config.load_global()
        cfg["connections"].pop("zoho")
        config.save_global(cfg)
        self.assertIn("not one of your connections", mcp.connection_lines("zoho")[0][1])


if __name__ == "__main__":
    unittest.main()
