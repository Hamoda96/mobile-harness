"""A local (stdio) MCP server that forwards to a remote one over Streamable HTTP.

Agent CLIs start `mobile-harness mcp run <name>` like any local server. For a remote
connection, the bridge reads JSON-RPC messages from stdin, sends each one to the remote
server with the connection's URL and headers, and writes the answers to stdout. The URL
and the headers stay in this process: they are in no file, no command line and no log.

It follows the MCP Streamable HTTP transport: each message is POSTed; an answer comes
back as JSON or as server-sent events; the session id from the first answer goes with
every later request; a request for an expired session starts a new session once.
"""

from __future__ import annotations

import itertools
import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterable, Iterator
from typing import IO, Any

ACCEPT = "application/json, text/event-stream"
SESSION_HEADER = "Mcp-Session-Id"
VERSION_HEADER = "MCP-Protocol-Version"
TIMEOUT_S = 300.0


def sse_events(lines: Iterable[bytes]) -> Iterator[str]:
    """The data of each server-sent event."""
    data: list[str] = []
    for raw in lines:
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        if not line:
            if data:
                yield "\n".join(data)
                data = []
            continue
        if line.startswith(":"):
            continue
        key, _, value = line.partition(":")
        if key == "data":
            data.append(value[1:] if value.startswith(" ") else value)
    if data:
        yield "\n".join(data)


class Bridge:
    def __init__(
        self,
        name: str,
        url: str,
        headers: dict[str, str],
        out: IO[bytes],
        timeout: float = TIMEOUT_S,
        opener: urllib.request.OpenerDirector | None = None,
    ) -> None:
        self.name = name
        self.url = url
        self.headers = dict(headers)
        self.out = out
        self.timeout = timeout
        self.opener = opener or urllib.request.build_opener()
        self.session = ""
        self.version = ""
        self.initialize: dict[str, Any] | None = None
        self._write_lock = threading.Lock()
        self._session_lock = threading.Lock()
        self._threads: list[threading.Thread] = []
        self._ids = itertools.count(1)
        self._closed = False
        self._secrets = sorted((v for v in (url, *headers.values()) if v), key=len, reverse=True)

    # ---- the loop ----------------------------------------------------------------------

    def run(self, stdin: Iterable[bytes]) -> int:
        for raw in stdin:
            if self._closed:
                break
            line = raw.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except ValueError:
                self.send(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": "Parse error"},
                    }
                )
                continue
            if _is_request(message) and message.get("method") == "initialize":
                self.initialize = message
                self.forward(message)  # the session must exist before anything else goes
            elif _is_request(message):
                thread = threading.Thread(target=self.forward, args=(message,), daemon=True)
                thread.start()
                self._threads.append(thread)
            else:
                self.forward(message)  # notifications and answers keep their order
        for thread in self._threads:
            thread.join(timeout=self.timeout)
        self.close()
        return 0

    def send(self, message: Any) -> None:
        data = json.dumps(message, ensure_ascii=True).encode("ascii") + b"\n"
        with self._write_lock:
            try:
                self.out.write(data)
                self.out.flush()
            except (BrokenPipeError, ValueError, OSError):
                self._closed = True  # the agent CLI went away

    # ---- one message -------------------------------------------------------------------

    def forward(self, message: Any, retried: bool = False) -> None:
        request = _is_request(message)
        request_id = message.get("id") if request else None
        initialize = request and message.get("method") == "initialize"
        session = self.session
        try:
            with self._post(message) as response:
                if initialize:
                    self.session = response.headers.get(SESSION_HEADER, "") or ""
                self._relay(response, request_id, initialize)
        except urllib.error.HTTPError as exc:
            exc.close()
            expired = exc.code == 404 and session and not initialize and not retried
            if expired and self._restart(session):
                self.forward(message, retried=True)
                return
            if request:
                self._fail(request_id, self._http_problem(exc.code))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            if request:
                reason = getattr(exc, "reason", None) or exc
                self._fail(request_id, f"could not reach the server ({reason})")

    def _post(self, message: Any) -> Any:
        headers = {**self.headers, "Content-Type": "application/json", "Accept": ACCEPT}
        if self.session:
            headers[SESSION_HEADER] = self.session
        if self.version:
            headers[VERSION_HEADER] = self.version
        body = json.dumps(message, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
        return self.opener.open(request, timeout=self.timeout)

    def _relay(self, response: Any, request_id: Any, initialize: bool) -> None:
        if getattr(response, "status", 200) == 202:
            response.read()
            return
        content_type = response.headers.get("Content-Type", "") or ""
        if "text/event-stream" in content_type:
            for data in sse_events(response):
                try:
                    message = json.loads(data)
                except ValueError:
                    continue
                if initialize:
                    self._take_version(message)
                self.send(message)
                if request_id is not None and _answers(message, request_id):
                    return  # the answer came; the server may keep the stream open
            if request_id is not None:
                self._fail(request_id, "the server closed the stream without an answer")
            return
        body = response.read()
        if not body.strip():
            if request_id is not None:
                self._fail(request_id, "the server sent an empty answer")
            return
        parsed = json.loads(body)
        for message in parsed if isinstance(parsed, list) else [parsed]:
            if initialize:
                self._take_version(message)
            self.send(message)

    def _take_version(self, message: Any) -> None:
        if isinstance(message, dict) and isinstance(message.get("result"), dict):
            self.version = str(message["result"].get("protocolVersion", "") or "")

    def _restart(self, expired: str) -> bool:
        """Start a new session after the server forgot ours. True if there is one."""
        with self._session_lock:
            if self.session != expired:
                return True  # another request started one already
            if self.initialize is None:
                return False
            self.session = ""
            again = {**self.initialize, "id": f"mobile-harness-restart-{next(self._ids)}"}
            try:
                with self._post(again) as response:
                    self.session = response.headers.get(SESSION_HEADER, "") or ""
                    response.read()
                done = {"jsonrpc": "2.0", "method": "notifications/initialized"}
                with self._post(done) as response:
                    response.read()
            except (urllib.error.URLError, OSError, ValueError):
                return False
            return True

    def _http_problem(self, code: int) -> str:
        if code in (401, 403):
            return (
                f"the server refused the credentials (HTTP {code}). "
                f"Check them with: mobile-harness connections check {self.name}"
            )
        return f"the server answered HTTP {code}"

    def _fail(self, request_id: Any, text: str) -> None:
        for secret in self._secrets:
            text = text.replace(secret, "***")
        error = {"code": -32603, "message": f"{self.name}: {text}"}
        self.send({"jsonrpc": "2.0", "id": request_id, "error": error})

    def close(self) -> None:
        """End the session on the server (best effort)."""
        if not self.session:
            return
        headers = {**self.headers, SESSION_HEADER: self.session}
        request = urllib.request.Request(self.url, headers=headers, method="DELETE")
        try:
            with self.opener.open(request, timeout=10) as response:
                response.read()
        except (urllib.error.URLError, OSError, ValueError):
            pass
        self.session = ""


def _is_request(message: Any) -> bool:
    return isinstance(message, dict) and "method" in message and "id" in message


def _answers(message: Any, request_id: Any) -> bool:
    return (
        isinstance(message, dict)
        and message.get("id") == request_id
        and ("result" in message or "error" in message)
    )
