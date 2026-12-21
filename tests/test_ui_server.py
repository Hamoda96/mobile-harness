"""Exercise the real loopback boundary against disposable repositories."""

import json
import os
import sys
import threading
from dataclasses import asdict
from http.client import HTTPConnection
from unittest.mock import patch

from mobile_harness import config
from mobile_harness.core import flow, snapshot
from mobile_harness.core.approvals import Approvals
from mobile_harness.core.tasks import Size, State, TaskType
from mobile_harness.guard.hook import run_hook
from mobile_harness.guard.policy import Policy, Verdict
from mobile_harness.paths import ProjectPaths
from mobile_harness.ui import chat, server
from mobile_harness.ui.events import Watcher

from .helpers import TempHomeTestCase, make_repo


class OfficeTests(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        self.root = make_repo(self.tmp / "app").resolve()
        self.paths = ProjectPaths(self.root).ensure()
        config.save_project(config.load_project(self.paths), self.paths)
        snapshot.ensure_excluded(self.root)
        self.h = flow.Harness.open(self.root)
        self.office = server.Office(start=self.root)
        self.thread = threading.Thread(target=self.office.serve_forever, args=(0.01,), daemon=True)
        self.thread.start()
        self.key = next(iter(self.office.registry.read()))
        self.base = "/api/projects/" + self.key + "/"

    def tearDown(self):
        self.office.shutdown()
        self.office.server_close()
        self.thread.join()
        super().tearDown()

    def request(self, path="state", data=None, method=None, code=200, **headers):
        c = HTTPConnection("127.0.0.1", self.office.server_port, timeout=5)
        try:
            auth = {
                "Authorization": "Bearer " + self.office.token,
                "Content-Type": "application/json",
                **headers,
            }
            c.request(
                method or ("POST" if data is not None else "GET"),
                path if path.startswith("/") else self.base + path,
                json.dumps(data) if data is not None else None,
                {k: v for k, v in auth.items() if v is not None},
            )
            res = c.getresponse()
            raw = res.read()
            self.assertEqual(code, res.status, raw[:300])
            return json.loads(raw) if raw else None
        finally:
            c.close()

    def test_boundary(self):
        self.assertEqual("127.0.0.1", self.office.server_address[0])
        for path in (
            "state",
            "events",
            "/api/projects",
            "/api/projects/browse",
            "/api/projects/voice",
            "evidence/foo/bar",
            "connections",
        ):
            self.request(path, Authorization=None, code=401)
            self.request(path, Authorization="Bearer wrong", code=401)
        self.request("action", {}, Authorization=None, code=401)
        self.request(Host="app.example", code=403)
        for origin in ("null", "https://bad.example", "http://localhost:1"):
            self.request(Origin=origin, code=403)
        self.request(Origin=self.office.url)
        self.request(Origin="tauri://localhost")
        self.request(
            method="OPTIONS", Origin="http://tauri.localhost", Authorization=None, code=204
        )
        self.request("/%2e%2e/server.py", code=404)

    def test_registry_and_setup(self):
        self.assertEqual(self.request("/api/projects")[0]["id"], self.key)
        root = make_repo(self.tmp / "other")
        entry = self.request("/api/projects", {"path": str(root)})
        url = "/api/projects/" + entry["id"]
        self.request(url + "/open", {"name": "Other"})
        self.request(
            url + "/setup",
            {"backend": "production", "providers": ["codex"], "lead": "codex"},
            code=400,
        )
        self.request(url + "/setup", {"backend": "test", "providers": ["codex"], "lead": "codex"})
        self.assertEqual(self.request(url + "/state")["roles"][0]["provider"], "codex")
        self.assertTrue((root / "AGENTS.md").exists())
        self.request(url, method="DELETE")
        self.assertTrue(root.exists())
        self.assertEqual(len(self.request("/api/projects")), 1)
        self.request("/api/projects", {"path": str(self.tmp)}, code=400)

    def task(self, state):
        t = self.h.store.create("Test", "Change", TaskType.FEATURE, Size.M)
        t.state = state
        t.base_tree = t.agent_tree = snapshot.write_tree(self.root)
        self.h.store.save(t)
        return t

    def act(self, kind, **kw):
        t = self.request()["task"]
        return self.request("action", dict(id=t["id"], revision=t["revision"], action=kind, **kw))

    @patch.object(flow, "start_background", return_value=flow.StepResult(True, "started"))
    def test_decisions(self, start):
        self.task(State.AWAITING_ANSWERS)
        self.act("answer", text="نعم")
        t = self.h.store.active()
        self.assertEqual(t.state, State.PLANNING)
        t.state = State.PLAN_READY
        t.add_receipt("plan_check", "", "PASS")
        self.h.store.save(t)
        self.act("approve")
        t = self.h.store.active()
        self.assertEqual(t.state, State.APPROVED)
        t.state = State.BLOCKED
        t.blocked_from = State.IMPLEMENTING
        self.h.store.save(t)
        self.act("retry")
        self.assertEqual(self.h.store.active().state, State.IMPLEMENTING)
        self.assertEqual(start.call_count, 3)
        self.act("rollback")
        self.assertIsNone(self.request()["task"])

    @patch.object(flow, "start_background", return_value=flow.StepResult(True, "started"))
    def test_include_edits_tested_close(self, start):
        self.task(State.REVIEW_READY)
        (self.root / "Main.kt").write_text("fun main() = 42")
        self.assertIn("fun main", self.request("diff")["patch"])
        self.act("include-edits")
        t = self.h.store.active()
        self.assertEqual(t.state, State.CHECKING)
        start.assert_called_once()
        t.state = State.REVIEW_READY
        self.h.store.save(t)
        self.act("tested", by="user")
        self.act("close")
        self.assertEqual(self.request()["spend"]["history"][-1]["state"], "closed")

    def test_changed_plan_and_private_files(self):
        t = self.task(State.PLAN_READY)
        self.h.save_json(t, "plan.json", {"steps": []})
        rev = self.request()["task"]["revision"]
        self.h.save_json(t, "plan.json", {"steps": [{"text": "replaced"}]})
        with patch.object(flow, "approve_plan") as approve:
            self.request("action", dict(action="approve", id=t.id, revision=rev), code=400)
            approve.assert_not_called()
        cfg = config.load_project(self.paths)
        cfg["paths"]["secrets"].append("sample.txt")
        config.save_project(cfg, self.paths)
        (self.root / "sample.txt").write_text("HIDDEN_DATA")
        (self.root / "app.kt").write_text("Bearer abcdef123456")
        diff = self.request("diff")
        self.assertEqual(diff["hidden"], 1)
        self.assertNotIn("HIDDEN_DATA", diff["patch"])
        self.assertNotIn("abcdef123456", diff["patch"])

    def test_guard(self):
        q = Approvals(self.paths.approvals)
        for decision in ("deny", "allow"):
            req = q.request("command", "git push", "needs consent")
            data = {**asdict(req), "action": decision}
            self.request("guard", dict(data, id="../bad"), code=400)
            self.request("guard", dict(data, digest="changed"), code=400)
            self.request("guard", data, code=200)
            self.request("guard", data, code=400)
            self.assertFalse(q.consume("command", "git push origin"))
            self.assertEqual(q.consume("command", "git push"), decision == "allow")
            self.assertFalse(q.consume("command", "git push"))

    def test_headless_guard(self):
        event = dict(cwd=str(self.root), tool_name="Bash", tool_input={"command": "git push"})
        _, out, _ = run_hook("claude", json.dumps(event), {"MOBILE_HARNESS_UI_LEAD": "1"})
        self.assertIn("deny", out)
        self.assertEqual(len(self.request()["approvals"]), 1)
        for name in ("mobile-harness", "harness", "mh", "python -m mobile_harness"):
            self.assertEqual(
                Policy(self.root).check_command(name + " ui --serve").verdict, Verdict.DENY
            )

    def test_board(self):
        card = self.request("board", dict(action="add", title="بحث", column="backlog"))
        self.request("board", dict(action="add", title="Second", column="todo"))
        self.request("board", dict(action="edit", id=card["id"], notes="Details"))
        self.request("board", dict(action="move", id=card["id"], column="todo", before="B2"))
        self.request(
            "board", dict(action="source", tool="zoho-sprints", project="App", scope="mine")
        )
        board = self.request("board")
        self.assertEqual(["B1", "B2"], [c["id"] for c in board["cards"]])
        self.assertEqual("todo", board["cards"][0]["column"])
        self.assertEqual("App", board["source"]["project"])
        self.request("board", dict(action="remove", id="B2"))
        self.request("board", dict(action="remove", id="B2"), code=400)
        self.request("board", dict(action="clear"), code=400)
        self.request("board", Authorization=None, code=401)
        w = Watcher(self.paths, chat.Chat(self.paths.dir))
        self.assertIn("board", dict(w.poll()))
        self.assertNotIn("board", dict(w.poll()))

    def test_connections(self):
        self.request("add", dict(kind="codex", name="work", dir=str(self.tmp / "work")))
        with patch("mobile_harness.providers.profiles.auth_status"):
            self.request("switch", dict(kind="codex", target="work"))
        self.assertEqual(config.load_project(self.paths)["providers"]["codex"], "work")
        self.request("add", dict(kind="mcp", name="linear-dev", url="https://mcp.linear.app/mcp"))
        self.request("switch", dict(kind="mcp", family="linear", target="linear-dev"))
        services = self.request("connections")["services"]
        self.assertTrue(any(s["name"] == "linear-dev" and s["active"] for s in services))
        self.request("add", dict(kind="mcp", name="unsafe", url="https://a/?token=test"), code=400)

    def test_role_switch_and_folder_browse(self):
        self.request("switch", dict(kind="role", role="planner", target="codex"))
        roles = {r["role"]: r for r in self.request()["roles"]}
        self.assertEqual(roles["planner"]["provider"], "codex")
        planner_order = config.load_project(self.paths)["roles"]["planner"]["providers"]
        self.assertEqual(planner_order[0], "codex")
        # Switching implementer reflects immediately even with a prior run and cooldown.
        t = self.task(State.REVIEW_READY)
        from mobile_harness.core.ledger import Run
        from mobile_harness.providers.errors import ErrorKind
        from mobile_harness.providers.fallback import Health

        self.h.ledger.record(Run(t.id, "implementer", "claude", None, "ok", 1.0))
        Health().mark_failure("agy", ErrorKind.UNKNOWN, detail="temp error")
        self.request("switch", dict(kind="role", role="implementer", target="agy"))
        roles = {r["role"]: r for r in self.request()["roles"]}
        self.assertEqual(roles["implementer"]["provider"], "agy")
        self.assertIsNone(Health().cooling_until("agy"))

    def test_voice_status_and_transcribe_fallback(self):
        import base64

        from mobile_harness.ui import voice

        with (
            patch.dict(os.environ, {"GEMINI_API_KEY": "test-key-123456"}, clear=False),
            patch.object(voice, "_whisper_setup", return_value=None),
        ):
            st = self.request("/api/projects/voice")
            self.assertEqual(st["active"], "gemini")
            self.assertTrue(st["backends"]["gemini"])
            with patch.object(voice, "_transcribe_gemini", return_value="عدل الشاشة") as gem:
                res = self.request(
                    "/api/projects/transcribe",
                    {
                        "audio": base64.b64encode(b"fake-audio-bytes").decode("ascii"),
                        "mime": "audio/webm",
                    },
                )
                gem.assert_called_once()
                self.assertEqual(res, {"text": "عدل الشاشة", "engine": "gemini"})
        with (
            patch.object(voice.credstore, "put") as put,
            patch.object(voice.credstore, "delete", return_value=True) as delete,
            patch.object(voice.credstore, "get", return_value="AIzaFakeKey123456"),
        ):
            saved = self.request(
                "/api/projects/voice", {"provider": "gemini", "key": "AIzaFakeKey123456"}
            )
            put.assert_called_once_with(voice.GEMINI_SECRET, "AIzaFakeKey123456")
            self.assertTrue(saved["backends"]["gemini"])
            self.request("/api/projects/voice", {"provider": "gemini", "clear": True})
            delete.assert_called_once_with(voice.GEMINI_SECRET)
        self.request("/api/projects/transcribe", {"audio": ""}, code=400)
        self.request("switch", dict(kind="efficiency", target="auto"))
        self.assertEqual(self.request("connections")["efficiency"], "auto")
        self.request("switch", dict(kind="efficiency", target="fast"))
        self.assertEqual(self.request("connections")["efficiency"], "fast")
        self.request("switch", dict(kind="efficiency", target="invalid"), code=400)
        self.request("switch", dict(kind="role", role="gates", target="codex"), code=400)
        from urllib.parse import quote

        listing = self.request(f"/api/projects/browse?path={quote(str(self.tmp))}")
        self.assertEqual(listing["path"], str(self.tmp.resolve()))
        app_entry = next(e for e in listing["entries"] if e["name"] == "app")
        self.assertTrue(app_entry["isGit"])
        self.assertTrue(app_entry["configured"])

    def test_stream(self):
        t = self.task(State.PLANNING)
        self.h.log.event("check", role="qa", session="private-id")
        (self.h.folder(t) / "runner.log").write_text("Bearer abcdef123456\n")
        c = HTTPConnection("127.0.0.1", self.office.server_port, timeout=4)
        c.request(
            "GET", self.base + "events", headers={"Authorization": "Bearer " + self.office.token}
        )
        with c.getresponse() as r:
            self.assertEqual(r.getheader("Content-Type"), "text/event-stream")
            first = b"".join(iter(r.readline, b": keepalive\n")).decode()
            for event in (
                "task_state",
                "spend",
                "approvals",
                "debug_event",
                "runner_log",
                "chat_done",
            ):
                self.assertIn("event: " + event, first)
            self.assertNotIn("abcdef123456", first)
            self.assertNotIn("private-id", first)
            self.assertEqual(r.readline(), b"\n")
            self.h.log.event("transition", role="qa")
            self.assertIn(b"debug_event", r.readline())
        c.close()

    def test_partial_lines(self):
        w = Watcher(self.paths, chat.Chat(self.paths.dir))
        path = self.paths.tasks_active / "x" / "runner.log"
        path.parent.mkdir()
        path.write_bytes(b"first")
        self.assertNotIn("runner_log", dict(w.poll()))
        with path.open("ab") as f:
            f.write(b" line\n")
        self.assertEqual(dict(w.poll())["runner_log"]["line"], "first line")
        self.assertEqual(list(w.poll()), [])

    def test_stream_protocol(self):
        self.assertEqual(
            chat.stream_text(
                '{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}'
            ),
            "ok",
        )
        self.assertEqual(
            chat.stream_text(
                '{"type":"assistant","message":{"content":[{"type":"text","text":"مرحبا"}]}}'
            ),
            "مرحبا",
        )
        self.assertFalse(chat.stream_text('{"type":"tool_result","text":"private"}'))

    def test_lead_subprocess(self):
        real = chat.subprocess.Popen
        calls = []

        def fake(argv, **kw):
            if "-p" not in argv:
                return real(argv, **kw)
            calls.append((argv, kw["env"]))
            reply = json.dumps(dict(type="result", session_id="one", result="Done"))
            return real(
                [sys.executable, "-c", f"import sys; sys.stdin.read(); print({reply!r})"], **kw
            )

        with (
            patch.object(chat.generator, "hook_installed", return_value=True),
            patch.object(self.h.registry["claude"], "executable", return_value="claude"),
            patch.object(chat.subprocess, "Popen", side_effect=fake),
            patch.dict(os.environ, MOBILE_HARNESS_UI_TOKEN=self.office.token),
        ):
            for _ in range(2):
                self.request("chat", dict(text="Hello"))
                self.office.chats[self.key].thread.join(5)
        self.assertIn("--resume", calls[-1][0])
        self.assertNotIn(self.office.token, calls[-1][1].values())
        self.assertEqual(self.request()["messages"][-1]["text"], "Done")
        self.assertNotIn("sessions", self.request())

    def test_runner_uses_an_independent_token(self):
        self.task(State.PLANNING)
        with (
            patch.dict(os.environ, MOBILE_HARNESS_UI_TOKEN=self.office.token),
            patch.object(flow.subprocess, "Popen") as popen,
        ):
            popen.return_value.pid = 9999999
            flow.start_background(self.h)
        env = popen.call_args.kwargs["env"]
        self.assertNotIn(self.office.token, env.values())
        self.assertNotIn("MOBILE_HARNESS_UI_TOKEN", env)
        self.assertTrue(env[flow.RUNNER_TOKEN_ENV])

    def test_adapter_sessions_are_separate(self):
        real = chat.subprocess.Popen
        calls = []
        frames = {
            "codex": '{"type":"thread.started","thread_id":"thread1"}\n'
            '{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}',
            "agy": '{"conversation_id":"conv1","response":"ok"}',
        }

        def fake(argv, **kw):
            if argv[0] not in frames:
                return real(argv, **kw)
            calls.append(argv)
            return real(
                [sys.executable, "-c", f"import sys; sys.stdin.read(); print({frames[argv[0]]!r})"],
                **kw,
            )

        for name, session in (("codex", "thread1"), ("agy", "conv1")):
            self.request("switch", dict(kind="lead", target=name))
            with (
                patch.object(chat.generator, "hook_installed", return_value=True),
                patch.object(self.h.registry[name], "executable", return_value=name),
                patch.object(chat.subprocess, "Popen", side_effect=fake),
            ):
                for _ in range(2):
                    self.request("chat", dict(text="Need advice"))
                    self.office.chats[self.key].thread.join(5)
            self.assertNotIn(session, calls[-2])
            self.assertIn(session, calls[-1])
            self.assertEqual(self.request()["messages"][-1]["text"], "ok")
