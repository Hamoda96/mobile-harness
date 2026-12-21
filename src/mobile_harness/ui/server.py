"""Loopback-only HTTP server for both browsers and the packaged webview."""

import contextlib
import json
import mimetypes
import os
import secrets
import signal
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from ..core import flow
from ..paths import ProjectPaths
from ..providers.fallback import Health
from ..redact import redact_obj
from . import settings, voice, workspace
from .chat import Chat
from .events import Watcher
from .registry import Registry

STATIC = Path(__file__).parent / "static"
TAURI = {"tauri://localhost", "http://tauri.localhost"}


def encode(data):
    return json.dumps(redact_obj(data), ensure_ascii=False).encode()


class Office(ThreadingHTTPServer):
    def __init__(self, port=0, start=None):
        self.token = secrets.token_urlsafe(32)
        self.registry = Registry(start)
        self.chats = {}
        self.owned = {}
        self.stop = threading.Event()
        self.mutations = threading.Lock()
        super().__init__(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self.server_port}"

    def server_close(self):
        self.stop.set()
        super().server_close()
        with self.mutations:
            for chat in list(self.chats.values()):
                chat.close()
            for h, task, pid in self.owned.values():
                with contextlib.suppress(OSError, RuntimeError):
                    if (flow._runner_info(h, task) or {}).get("pid") == pid:
                        flow.stop_runner(h, task)

    def listing(self):
        projects = []
        for key, item in self.registry.read().items():
            chat = self.chats.get(key)
            projects.append(workspace.summary(item, chat and chat.busy))
        return sorted(projects, key=lambda p: p["lastOpened"], reverse=True)

    def chat(self, key, root):
        return self.chats.setdefault(key, Chat(ProjectPaths(root).dir))


class Handler(BaseHTTPRequestHandler):
    server: Office
    timeout = 15

    def log_message(self, *args):
        pass  # never put private URLs or headers in a log

    def headers_for(self, code, mime, length=None):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; "
            "base-uri 'none'; frame-ancestors 'none'; object-src 'none'; form-action 'none'",
        )
        origin = self.headers.get("Origin")
        if origin in TAURI:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            self.send_header("Vary", "Origin")
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def send(self, data, code=200, mime="application/json"):
        body = data if isinstance(data, bytes) else encode(data)
        self.headers_for(code, mime, len(body))
        self.wfile.write(body)

    def handle_request(self):
        host = self.headers.get("Host")
        origin = self.headers.get("Origin")
        port = self.server.server_port
        if (
            self.headers.get_all("Host") != [host]
            or host not in (f"127.0.0.1:{port}", f"localhost:{port}")
            or len(self.headers.get_all("Origin", [])) > 1
            or origin not in {None, f"http://{host}", *TAURI}
        ):
            return self.send({"error": "Invalid host or origin."}, 403)
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)
        if not path.startswith("/api/"):
            if self.command == "GET":
                asset = (STATIC / (path[1:] or "index.html")).resolve()
                if asset.is_relative_to(STATIC.resolve()) and asset.is_file():
                    return self.send(
                        asset.read_bytes(),
                        mime=mimetypes.guess_type(asset)[0] or "application/octet-stream",
                    )
            return self.send({"error": "Asset not found."}, 404)
        if self.command == "OPTIONS":
            return self.send(b"", 204 if origin in TAURI else 403)
        auth = self.headers.get("Authorization", "")
        if self.headers.get_all("Authorization") != [auth] or not secrets.compare_digest(
            auth.encode(), f"Bearer {self.server.token}".encode()
        ):
            return self.send({"error": "Authentication required."}, 401)
        parts = path.split("/")[2:]
        if parts[0] != "projects":
            return self.send({"error": "Unknown route."}, 404)
        data = {}
        if self.command == "POST":
            size = int(self.headers.get("Content-Length", "0"))
            max_bytes = 15 * 1024 * 1024 if parts == ["projects", "transcribe"] else 262144
            if not 0 < size <= max_bytes or self.headers.get_content_type() != "application/json":
                return self.send({"error": "Send a valid JSON payload."}, 400)
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object.")
        if self.command == "GET":
            return self.read(parts, query)
        with self.server.mutations:
            if self.server.stop.is_set():
                return
            return self.send(self.change(parts, data))

    def read(self, parts, query):
        if len(parts) == 1:
            return self.send(self.server.listing())
        if len(parts) == 2 and parts[1] == "browse":
            return self.send(settings.browse(query.get("path", [""])[0]))
        if len(parts) == 2 and parts[1] == "voice":
            return self.send(voice.status())
        _, key, route, *rest = parts
        root = self.server.registry.root(key)
        chat = self.server.chat(key, root)
        if route == "events":
            return self.stream(Watcher(ProjectPaths(root), chat))
        handlers = {
            "setup": lambda: settings.options(root),
            "connections": lambda: settings.hub(root),
            "accounts": settings.status,
            "doctor": lambda: settings.health(root),
        }
        if route in handlers:
            return self.send(handlers[route]())
        h = flow.Harness.open(root)
        if route == "state":
            return self.send(workspace.state(h, chat))
        if route == "board":
            return self.send(workspace.board_state(h))
        if route == "diff":
            return self.send(workspace.diff(h))
        if route == "evidence" and len(rest) == 2:
            task = h.store.require_active()
            if task.id == rest[0]:
                photo = workspace.photos(h, task)[rest[1]].read_bytes()
                return self.send(
                    photo, mime="image/png" if photo.startswith(b"\x89") else "image/jpeg"
                )
        raise KeyError

    def change(self, parts, data):
        reg = self.server.registry
        if self.command == "DELETE":
            _, key = parts
            reg.remove(key)
            return {}
        if len(parts) == 1:
            return reg.add(Path(data["path"]), data.get("name", ""))
        if len(parts) == 2 and parts[1] == "voice":
            return voice.configure(data)
        if len(parts) == 2 and parts[1] == "transcribe":
            return voice.transcribe(data)
        _, key, route = parts
        root = reg.root(key)
        if route == "open":
            return reg.add(root, data.get("name", ""))
        if route == "setup":
            return settings.setup(root, data)
        h = flow.Harness.open(root)
        chat = self.server.chat(key, root)
        if route == "action":
            return workspace.action(h, data, self.server.owned)
        if route == "board":
            return workspace.board_change(h, data)
        if route == "guard":
            return workspace.guard(h, data)
        if route == "chat":
            if not data["text"].strip():
                raise ValueError("Enter a message.")
            chat.start(h, data["text"].strip())
            return {"busy": True}
        if route == "cooldown":
            provider, _, profile = data["key"].partition(":")
            return {"cleared": Health().clear(provider, profile=profile)}
        if route == "probe":
            return settings.probe(data["name"])
        if route == "add":
            return settings.add(data)
        if route == "switch":
            if chat.busy or ((task := h.store.active()) and flow.runner_alive(h, task)):
                raise ValueError("Wait for the active run to finish before switching.")
            return settings.switch(root, data)
        raise KeyError

    def stream(self, watcher):
        self.headers_for(200, "text/event-stream")
        self.streaming = True
        ticks = 0
        while not self.server.stop.is_set():
            for kind, data in watcher.poll():
                self.wfile.write(f"event: {kind}\ndata: ".encode() + encode(data) + b"\n\n")
            if ticks % 12 == 0:
                self.wfile.write(b": keepalive\n\n")
            self.wfile.flush()
            ticks += 1
            self.server.stop.wait(0.6)

    def dispatch(self):
        try:
            self.handle_request()
        except (ConnectionError, TimeoutError):
            pass
        except Exception as exc:
            if getattr(self, "streaming", False):
                return
            if isinstance(exc, KeyError):
                self.send({"error": "Resource not found."}, 404)
            elif isinstance(exc, (RuntimeError, ValueError)):
                self.send({"error": str(exc)}, 400)
            else:
                self.send(
                    {"error": "Could not complete the request. Check project and inputs."}, 400
                )

    do_GET = do_POST = do_DELETE = do_OPTIONS = dispatch


def launch(port: int, *, serve: bool, browser: bool):
    if not 0 <= port <= 65535:
        raise ValueError("Invalid port.")
    with Office(port) as office:
        office.timeout = 0.3
        signal.signal(signal.SIGTERM, lambda *_: office.stop.set())
        if serve:
            print(json.dumps({"url": office.url, "token": office.token}), flush=True)
            if os.environ.get("MOBILE_HARNESS_UI_DESKTOP"):

                def monitor():
                    sys.stdin.buffer.read(1)
                    office.stop.set()

                threading.Thread(target=monitor, daemon=True).start()
        else:
            link = f"{office.url}/#{office.token}"
            print(f"Private office link (do not share)  {link}", flush=True)
            if browser:
                webbrowser.open(link)
        with contextlib.suppress(KeyboardInterrupt):
            while not office.stop.is_set():
                office.handle_request()
    return 0
