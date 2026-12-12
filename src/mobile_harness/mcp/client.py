"""A tiny MCP client over stdio, to check that a server starts and lists its tools."""

from __future__ import annotations

import json
import queue
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from .. import __version__

PROTOCOL_VERSION = "2025-06-18"


@dataclass
class Probe:
    ok: bool
    server: str = ""  # the name and version the server reports
    tools: list[str] = field(default_factory=list)
    problem: str = ""


def probe(argv: list[str], env: dict[str, str] | None = None, timeout: float = 60.0) -> Probe:
    """Start the server, initialize, list its tools, and stop it."""
    try:
        process = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
    except OSError as exc:
        return Probe(False, problem=f"could not start it ({exc.strerror or exc})")
    lines: queue.Queue[bytes | None] = queue.Queue()
    errors: list[bytes] = []

    def read_out() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            lines.put(line)
        lines.put(None)

    def read_err() -> None:
        assert process.stderr is not None
        for line in process.stderr:
            errors.append(line)
            del errors[:-20]

    readers = [
        threading.Thread(target=read_out, daemon=True),
        threading.Thread(target=read_err, daemon=True),
    ]
    for reader in readers:
        reader.start()
    deadline = time.monotonic() + timeout
    ids = iter(range(1, 1000))

    def send(message: dict[str, Any]) -> None:
        assert process.stdin is not None
        process.stdin.write(json.dumps(message).encode("utf-8") + b"\n")
        process.stdin.flush()

    def call(method: str, params: dict[str, Any]) -> dict[str, Any]:
        request_id = next(ids)
        send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError(f"no answer to {method} in {timeout:.0f} seconds")
            try:
                line = lines.get(timeout=left)
            except queue.Empty as exc:
                raise TimeoutError(f"no answer to {method} in {timeout:.0f} seconds") from exc
            if line is None:
                raise EOFError("it stopped")
            try:
                message = json.loads(line)
            except ValueError:
                continue  # not a protocol line
            if isinstance(message, dict) and message.get("id") == request_id:
                if "error" in message:
                    error = message["error"]
                    text = error.get("message", error) if isinstance(error, dict) else error
                    raise RuntimeError(str(text))
                result = message.get("result")
                return result if isinstance(result, dict) else {}

    try:
        result = call(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "mobile-harness", "version": __version__},
            },
        )
        info = result.get("serverInfo") or {}
        server = " ".join(str(info.get(k, "")) for k in ("name", "version")).strip()
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        tools: list[str] = []
        cursor = None
        for _ in range(50):
            params = {"cursor": cursor} if cursor else {}
            page = call("tools/list", params)
            tools += [str(t.get("name")) for t in page.get("tools", []) if isinstance(t, dict)]
            cursor = page.get("nextCursor")
            if not cursor:
                break
        return Probe(True, server, tools)
    except (TimeoutError, EOFError, RuntimeError, OSError) as exc:
        last = b"".join(errors[-3:]).decode("utf-8", errors="replace").strip()
        detail = f"{exc}" + (f": {last.splitlines()[-1]}" if last else "")
        return Probe(False, problem=detail)
    finally:
        try:
            if process.stdin is not None:
                process.stdin.close()
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
            process.wait()
        for reader in readers:
            reader.join(timeout=2)
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()
