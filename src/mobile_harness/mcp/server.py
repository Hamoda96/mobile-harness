"""mobile-harness's own MCP server: what only the harness may do for an agent.

The agent CLIs start it from the project's MCP config (`mobile-harness mcp serve`, over
stdio). It has one tool, for the device tester: `fill_test_account` types a test account's
user name or password into the app, so the agent never sees the password. It works only
while a device test runs, on that test's device, and the guard lets only the tester use
it. See testaccounts.py and docs/device-testing.md.

The protocol is newline-delimited JSON-RPC 2.0, as in the MCP stdio transport.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any

from .. import __version__, testaccounts
from ..paths import find_project_root

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
NAME = "mobile-harness"

TOOLS: list[dict[str, Any]] = [
    {
        "name": testaccounts.TOOL,
        "title": "Type a test account's user name or password",
        "description": (
            "Only in a device test: types a test account's user name or password into a text "
            "field of the app, through agent-device, in this test's session and device. You "
            "never see the password, and the answer never contains it. Give the field as a "
            "ref from your latest snapshot, like @e7. Take a new snapshot after it."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "account": {"type": "string", "description": "the test account's name, like qa"},
                "field": {"type": "string", "enum": list(testaccounts.FIELDS)},
                "target": {
                    "type": "string",
                    "description": "the text field's ref from your latest snapshot, like @e7",
                },
            },
            "required": ["account", "field", "target"],
            "additionalProperties": False,
        },
        "annotations": {"destructiveHint": False, "openWorldHint": False},
    }
]

Fill = Callable[[Path, str, str, str], tuple[bool, str]]


def project_root(env: dict[str, str] | None = None) -> Path | None:
    env = dict(os.environ if env is None else env)
    start = env.get("MOBILE_HARNESS_ROOT") or os.getcwd()
    return find_project_root(Path(start))


def _result(message_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": message_id, "result": result}


def _error(message_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": message}}


def _text(text: str, *, error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": error}


def handle(message: Any, root: Path | None, fill: Fill | None = None) -> dict[str, Any] | None:
    """The answer to one message, or None for a notification."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, -32600, "Invalid request")
    method = message.get("method")
    message_id = message.get("id")
    if "id" not in message:
        return None  # a notification: initialized, cancelled...
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    if method == "initialize":
        asked = str(params.get("protocolVersion", ""))
        version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        return _result(
            message_id,
            {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": NAME, "version": __version__},
                "instructions": "Device tests only: types test account logins into the app.",
            },
        )
    if method == "ping":
        return _result(message_id, {})
    if method == "tools/list":
        return _result(message_id, {"tools": TOOLS})
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        if name != testaccounts.TOOL:
            return _error(message_id, -32602, f"Unknown tool: {name}")
        if root is None:
            return _result(message_id, _text("No project here: open the app's folder.", error=True))
        account, field, target = (str(arguments.get(k, "")) for k in ("account", "field", "target"))
        try:
            ok, text = (fill or testaccounts.fill)(root, account, field, target)
        except Exception as exc:  # the agent gets a message, never a trace with values in it
            ok, text = False, f"The harness could not type it ({type(exc).__name__})."
        return _result(message_id, _text(text, error=not ok))
    return _error(message_id, -32601, f"Method not found: {method}")


def serve(
    stdin: IO[str] | None = None,
    stdout: IO[str] | None = None,
    root: Path | None = None,
    fill: Fill | None = None,
) -> int:
    """Answer until the client closes stdin. Only protocol lines go to stdout."""
    if stdin is None:
        for stream in (sys.stdin, sys.stdout):
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:  # MCP speaks UTF-8, whatever the console's code page
                reconfigure(encoding="utf-8", newline="\n" if stream is sys.stdout else None)
    reader = stdin or sys.stdin
    writer = stdout or sys.stdout
    where = root if root is not None else project_root()
    for line in reader:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            answer: dict[str, Any] | None = _error(None, -32700, "Parse error")
        else:
            if isinstance(message, list):  # a batch (older protocol versions)
                answers = [a for m in message if (a := handle(m, where, fill)) is not None]
                if answers:
                    writer.write(json.dumps(answers) + "\n")
                    writer.flush()
                continue
            answer = handle(message, where, fill)
        if answer is not None:
            writer.write(json.dumps(answer, ensure_ascii=False) + "\n")
            writer.flush()
    return 0
