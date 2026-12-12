"""Your own MCP servers ("connections"), defined once on this computer.

Many people already set up servers in one agent CLI: a ticket tracker in Codex, a design
tool in Claude Code. A connection is one definition that mobile-harness can add to every
agent CLI of a project, with `mobile-harness mcp add <name>`.

Secrets never go into a config file:

- A value can be a reference: `secret:<name>` (kept in your credential store, see
  credstore.py) or `env:<VAR>` (read from the environment).
- A server that needs a reference runs as `mobile-harness mcp run <name>`, which reads the
  values when an agent CLI starts it. A remote server is reached through a small bridge in
  that process (bridge.py), so even a URL with a key in it stays out of every file and
  every command line.
"""

from __future__ import annotations

import json
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from .. import credstore
from ..redact import looks_like_secret
from .catalog import Server, find

SECRET_REF = "secret:"
ENV_REF = "env:"
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")  # a name all three CLIs accept
LAUNCHER = "mobile-harness"
SECRET_NAME = re.compile(
    r"(?i)token|secret|passw|api[_-]?key|apikey|auth|credential|cookie|session|private"
    r"|(?:^|[_-])key(?:$|[_-])|(?:^|[_-])pat(?:$|[_-])"
)
SECRET_FLAG = re.compile(r"(?i)^--?(?:[a-z-]*(?:token|secret|passw|api-?key|auth)[a-z-]*|key)$")
TEMPLATE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
KEYED_SEGMENT = re.compile(r"^[A-Za-z0-9_\-]{20,}$")
CLI_ORDER = ("claude", "codex", "agy")


class ConnectionProblem(ValueError):
    """A connection cannot be used or imported; the message says why (no secrets in it)."""


class MissingValue(ConnectionProblem):
    pass


@dataclass(frozen=True)
class Connection:
    name: str
    transport: str  # stdio or http
    command: str = ""
    args: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    cwd: str = ""
    url: str = ""
    headers: tuple[tuple[str, str], ...] = ()
    about: str = ""
    source: str = ""  # imported from claude, codex or agy; "" when you added it

    # ---- references ----------------------------------------------------------------------

    def fields(self) -> list[tuple[str, str]]:
        """(field, value) for every value that can hold a secret."""
        out = [("command", self.command), ("cwd", self.cwd), ("url", self.url)]
        out += [(f"arg/{i}", a) for i, a in enumerate(self.args)]
        out += [(f"env/{k}", v) for k, v in self.env]
        out += [(f"header/{k}", v) for k, v in self.headers]
        return [(f, v) for f, v in out if v]

    @property
    def secrets(self) -> list[str]:
        """The names of the secrets it uses, in the credential store."""
        return [v[len(SECRET_REF) :] for _, v in self.fields() if v.startswith(SECRET_REF)]

    @property
    def env_refs(self) -> list[str]:
        return [v[len(ENV_REF) :] for _, v in self.fields() if v.startswith(ENV_REF)]

    @property
    def needs_launcher(self) -> bool:
        """True when the agent CLIs start it through `mobile-harness mcp run`."""
        return bool(self.secrets or self.env_refs or self.cwd)

    # ---- showing and saving --------------------------------------------------------------

    def shown(self) -> str:
        """One line, with every secret hidden."""

        def show(value: str) -> str:
            if value.startswith(SECRET_REF):
                return "***"
            if value.startswith(ENV_REF):
                return f"${value[len(ENV_REF) :]}"
            return value

        if self.transport == "http":
            where = (
                "a remote server whose URL is kept secret"
                if self.url.startswith(SECRET_REF)
                else f"remote {show(self.url)}"
            )
            if self.headers:
                where += f" (headers: {', '.join(k for k, _ in self.headers)})"
            return where
        text = " ".join(show(v) for v in (self.command, *self.args))
        if self.env:
            text += f" (env: {', '.join(k for k, _ in self.env)})"
        return text

    def to_cfg(self) -> dict[str, Any]:
        data: dict[str, Any] = {"transport": self.transport}
        if self.transport == "http":
            data["url"] = self.url
            if self.headers:
                data["headers"] = dict(self.headers)
        else:
            data["command"] = self.command
            data["args"] = list(self.args)
            if self.env:
                data["env"] = dict(self.env)
            if self.cwd:
                data["cwd"] = self.cwd
        if self.about:
            data["about"] = self.about
        if self.source:
            data["source"] = self.source
        return data

    def server(self) -> Server:
        """The definition the agent CLIs get (see mcp.plan)."""
        about = self.about or f"your server, {self.shown()}"
        source = f"imported from {self.source}" if self.source else "added by you"
        common: dict[str, Any] = {
            "name": self.name,
            "title": self.name,
            "about": about,
            "publisher": "yours",
            "source": source,
            "platforms": (),
            "tier": "yours",
        }
        if self.needs_launcher:
            return Server(**common, command=LAUNCHER, args=("mcp", "run", self.name))
        if self.transport == "http":
            return Server(**common, url=self.url, headers=self.headers)
        return Server(**common, command=self.command, args=self.args, env=self.env)


def from_cfg(name: str, data: Mapping[str, Any]) -> Connection:
    def pairs(value: Any) -> tuple[tuple[str, str], ...]:
        return tuple((str(k), str(v)) for k, v in value.items()) if isinstance(value, dict) else ()

    args = data.get("args") or []
    return Connection(
        name=name,
        transport="http" if data.get("transport") == "http" or data.get("url") else "stdio",
        command=str(data.get("command", "")),
        args=tuple(str(a) for a in args) if isinstance(args, list) else (),
        env=pairs(data.get("env")),
        cwd=str(data.get("cwd", "")),
        url=str(data.get("url", "")),
        headers=pairs(data.get("headers")),
        about=str(data.get("about", "")),
        source=str(data.get("source", "")),
    )


def load(cfg: Mapping[str, Any]) -> dict[str, Connection]:
    found = cfg.get("connections") or {}
    if not isinstance(found, dict):
        return {}
    return {name: from_cfg(name, value) for name, value in found.items() if isinstance(value, dict)}


def problems(cfg: Mapping[str, Any]) -> list[str]:
    """Config problems, for `config.validate`."""
    out = []
    for conn in load(cfg).values():
        if not NAME.match(conn.name):
            out.append(f"connections.{conn.name}: use letters, digits, - or _ (up to 64)")
        if conn.transport == "http" and not conn.url:
            out.append(f"connections.{conn.name} needs a url")
        if conn.transport == "stdio" and not conn.command:
            out.append(f"connections.{conn.name} needs a command")
        if find(conn.name) is not None:
            out.append(f"connections.{conn.name} has the name of a catalog server")
    return out


# ---- running ---------------------------------------------------------------------------


def resolve(conn: Connection, environ: Mapping[str, str] | None = None) -> Connection:
    """The connection with every reference replaced by its value. Never logged."""
    environ = os.environ if environ is None else environ

    def value(text: str) -> str:
        if text.startswith(SECRET_REF):
            name = text[len(SECRET_REF) :]
            found = credstore.get(name)
            if found is None:
                raise MissingValue(
                    f"{conn.name} needs the secret {name}, which is not in "
                    f"{credstore.describe()}. Run: mobile-harness connections secret {name}"
                )
            return found
        if text.startswith(ENV_REF):
            var = text[len(ENV_REF) :]
            if var not in environ:
                raise MissingValue(f"{conn.name} needs the environment variable {var}")
            return environ[var]
        return text

    return replace(
        conn,
        command=value(conn.command),
        args=tuple(value(a) for a in conn.args),
        env=tuple((k, value(v)) for k, v in conn.env),
        cwd=value(conn.cwd),
        url=value(conn.url),
        headers=tuple((k, value(v)) for k, v in conn.headers),
    )


def missing_secrets(conn: Connection) -> list[str]:
    return [name for name in conn.secrets if credstore.get(name) is None]


def launch(name: str, cfg: Mapping[str, Any]) -> int:
    """`mobile-harness mcp run <name>`: what an agent CLI starts. Only protocol on stdout."""
    import shutil
    import subprocess
    import sys

    from .bridge import Bridge

    conn = load(cfg).get(name)
    if conn is None:
        print(f"mobile-harness: there is no connection named {name}", file=sys.stderr)
        return 1
    try:
        live = resolve(conn)
    except MissingValue as exc:
        print(f"mobile-harness: {exc}", file=sys.stderr)
        return 1
    if live.transport == "http":
        bridge = Bridge(name, live.url, dict(live.headers), sys.stdout.buffer)
        return bridge.run(sys.stdin.buffer)
    env = {**os.environ, **dict(live.env)}
    command = shutil.which(live.command, path=env.get("PATH")) or live.command
    if os.name == "posix":
        if live.cwd:
            os.chdir(live.cwd)
        os.execvpe(command, [command, *live.args], env)  # the server takes over this process
        return 1  # not reached
    return subprocess.run([command, *live.args], env=env, cwd=live.cwd or None).returncode


# ---- finding the servers you already have --------------------------------------------------


@dataclass
class Found:
    """A server found in one of your agent CLIs' own configs."""

    conn: Connection  # plain values, as found (secrets included: never print them)
    where: list[str]  # claude, codex (this project), ...
    secrets: dict[str, str] = field(default_factory=dict)  # field -> value for the store
    problem: str = ""  # why it cannot be imported, or ""
    notes: list[str] = field(default_factory=list)

    def shown(self) -> str:
        return hidden(self).shown()


def hidden(found: Found) -> Connection:
    """The found connection with its secrets replaced by references (nothing saved)."""
    conn = found.conn
    refs = {f: f"{SECRET_REF}{conn.name}/{f}" for f in found.secrets}
    return replace(
        conn,
        command=refs.get("command", conn.command),
        cwd=refs.get("cwd", conn.cwd),
        url=refs.get("url", conn.url),
        args=tuple(refs.get(f"arg/{i}", a) for i, a in enumerate(conn.args)),
        env=tuple((k, refs.get(f"env/{k}", v)) for k, v in conn.env),
        headers=tuple((k, refs.get(f"header/{k}", v)) for k, v in conn.headers),
    )


def config_files(home: Path | None = None) -> dict[str, list[Path]]:
    """Where each CLI keeps the servers you added for every project."""
    home = home or Path.home()
    claude = []
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        claude.append(Path(os.environ["CLAUDE_CONFIG_DIR"]).expanduser() / ".claude.json")
    claude.append(home / ".claude.json")
    codex_home = (
        Path(os.environ["CODEX_HOME"]).expanduser()
        if os.environ.get("CODEX_HOME")
        else (home / ".codex")
    )
    return {
        "claude": list(dict.fromkeys(claude)),
        "codex": [codex_home / "config.toml"],
        "agy": [home / ".gemini" / "config" / "mcp_config.json"],
    }


def _read_entries(cli: str, path: Path, root: Path | None) -> list[tuple[str, dict[str, Any], str]]:
    """(name, entry, where) for each server in one config file."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    try:
        data = tomllib.loads(text) if cli == "codex" else json.loads(text)
    except (ValueError, tomllib.TOMLDecodeError):
        return []
    if not isinstance(data, dict):
        return []
    key = "mcp_servers" if cli == "codex" else "mcpServers"
    out = []
    servers = data.get(key, {})
    if isinstance(servers, dict):
        out += [(n, e, cli) for n, e in servers.items() if isinstance(e, dict)]
    projects = data.get("projects", {}) if cli == "claude" else {}
    if root is not None and isinstance(projects, dict):
        for project in dict.fromkeys(
            (str(root), root.as_posix(), str(root.resolve()), root.resolve().as_posix())
        ):
            local = projects.get(project, {})
            local_servers = local.get("mcpServers", {}) if isinstance(local, dict) else {}
            if isinstance(local_servers, dict):
                where = "claude (this project)"
                out += [(n, e, where) for n, e in local_servers.items() if isinstance(e, dict)]
    return out


def _expand(text: str, *sources: Mapping[str, str]) -> str:
    """${VAR} and ${VAR:-default}, as the CLIs read them. Raises MissingValue."""

    def one(match: re.Match[str]) -> str:
        var, default = match.group(1), match.group(2)
        for source in sources:
            if var in source:
                return source[var]
        if default is not None:
            return default
        raise MissingValue(f"it uses ${{{var}}}, which is not set in this terminal")

    return TEMPLATE.sub(one, text)


def _unwrap_mcp_remote(command: str, args: list[str]) -> tuple[str, dict[str, str]] | str | None:
    """`npx mcp-remote <url> --header K:V`: (url, headers); a problem text; or None."""
    program = Path(command).name.lower().removesuffix(".cmd").removesuffix(".exe")
    rest = list(args)
    if program in ("npx", "bunx", "pnpx"):
        while rest and rest[0].startswith("-"):
            rest.pop(0)
        if not rest or not re.match(r"^mcp-remote(@[\w.\-]+)?$", rest[0]):
            return None
        rest.pop(0)
    elif program != "mcp-remote":
        return None
    url, headers, i = "", {}, 0
    while i < len(rest):
        arg = rest[i]
        if arg == "--header" and i + 1 < len(rest):
            name, _, value = rest[i + 1].partition(":")
            headers[name.strip()] = value.strip()
            i += 2
        elif arg == "--transport" and i + 1 < len(rest):
            if rest[i + 1] == "sse-only":
                return "it uses the older SSE transport, which Codex and Antigravity cannot use"
            i += 2
        elif arg in ("--allow-http", "--debug", "--silent") or arg.isdigit():
            i += 1
        elif not url and arg.startswith(("https://", "http://")):
            url = arg
            i += 1
        else:
            return f"it uses the mcp-remote option {arg.split('=')[0]}, which is not supported"
    return (url, headers) if url else "mcp-remote has no server URL"


def _normalize(name: str, entry: dict[str, Any], where: str, environ: Mapping[str, str]) -> Found:
    blank = Connection(name=name, transport="stdio")
    found = Found(blank, [where])
    cli = where.split(" ")[0]
    if entry.get("disabled") is True or entry.get("enabled") is False:
        found.problem = f"it is turned off in {cli}"
        return found
    kind = str(entry.get("type") or entry.get("transport") or "")
    url = str(entry.get("url") or entry.get("serverUrl") or entry.get("httpUrl") or "")
    if kind == "sse" or entry.get("sseUrl"):
        found.problem = "it uses the older SSE transport, which Codex and Antigravity cannot use"
        return found
    if entry.get("headersHelper") or entry.get("http_headers_helper"):
        found.problem = f"it makes its headers with a helper command that only {cli} runs"
        return found
    try:
        if url:
            headers = {str(k): str(v) for k, v in (entry.get("headers") or {}).items()}
            headers.update({str(k): str(v) for k, v in (entry.get("http_headers") or {}).items()})
            for header, var in (entry.get("env_http_headers") or {}).items():
                headers[str(header)] = f"${{{var}}}"
            if entry.get("bearer_token_env_var"):
                headers["Authorization"] = f"Bearer ${{{entry['bearer_token_env_var']}}}"
            conn = Connection(
                name,
                "http",
                url=_expand(url, environ),
                headers=tuple((k, _expand(v, environ)) for k, v in headers.items()),
            )
        else:
            command = str(entry.get("command") or "")
            if not command:
                found.problem = "it has neither a command nor a URL"
                return found
            args = [str(a) for a in entry.get("args") or []]
            env = {str(k): str(v) for k, v in (entry.get("env") or {}).items()}
            for item in entry.get("env_vars") or []:  # Codex: forwarded from your environment
                var = str(item.get("name", "")) if isinstance(item, dict) else str(item)
                if var and var not in env:
                    env[var] = f"${{{var}}}"
            remote = _unwrap_mcp_remote(command, args)
            if isinstance(remote, str):
                found.problem = remote
                return found
            if remote is not None:
                remote_url, headers = remote
                plain_env = {k: _expand(v, environ) for k, v in env.items()}
                conn = Connection(
                    name,
                    "http",
                    url=_expand(remote_url, plain_env, environ),
                    headers=tuple((k, _expand(v, plain_env, environ)) for k, v in headers.items()),
                )
                found.notes.append("it ran through mcp-remote; mobile-harness connects directly")
            else:
                conn = Connection(
                    name,
                    "stdio",
                    command=_expand(command, environ),
                    args=tuple(_expand(a, environ) for a in args),
                    env=tuple((k, _expand(v, environ)) for k, v in env.items()),
                    cwd=_expand(str(entry.get("cwd") or ""), environ),
                )
    except MissingValue as exc:
        found.problem = str(exc)
        return found
    found.conn = replace(conn, source=cli)
    found.secrets = secret_fields(conn)
    return found


def secret_url(url: str) -> bool:
    """A URL that carries a credential: a password, a key in the query or the path."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return True
    if parts.username or parts.password:
        return True
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if SECRET_NAME.search(key) or len(value) >= 16:
            return True
    for segment in parts.path.split("/"):
        if KEYED_SEGMENT.match(segment) and any(c.isdigit() for c in segment):
            return True
    host = (parts.hostname or "").lower()
    return host.endswith(".zohomcp.com")  # Zoho MCP URLs always carry the key


def secret_fields(conn: Connection) -> dict[str, str]:
    """field -> value for every value that looks like a credential."""
    found: dict[str, str] = {}
    if conn.url and secret_url(conn.url):
        found["url"] = conn.url
    for key, value in conn.headers:
        if value and (SECRET_NAME.search(key) or looks_like_secret(value)):
            found[f"header/{key}"] = value
    for key, value in conn.env:
        if value and (SECRET_NAME.search(key) or looks_like_secret(f"{key}={value}")):
            found[f"env/{key}"] = value
    previous = ""
    for index, arg in enumerate(conn.args):
        flag, has_value, value = arg.partition("=")
        if (
            (SECRET_FLAG.match(previous) and not arg.startswith("-"))
            or (has_value and SECRET_FLAG.match(flag) and value)
            or (arg.startswith(("https://", "http://")) and secret_url(arg))
            or looks_like_secret(arg)
        ):
            found[f"arg/{index}"] = arg
        previous = arg
    return found


def discover(
    home: Path | None = None,
    root: Path | None = None,
    environ: Mapping[str, str] | None = None,
    have: Mapping[str, Connection] | None = None,
) -> list[Found]:
    """The servers in your agent CLIs' own configs, ready to import (or why not)."""
    environ = os.environ if environ is None else environ
    have = have or {}
    files = config_files(home)
    found: dict[str, Found] = {}
    for cli in CLI_ORDER:
        for path in files[cli]:
            for name, entry, where in _read_entries(cli, path, root):
                item = _normalize(name, entry, where, environ)
                if name in found:
                    first = found[name]
                    if item.conn == replace(first.conn, source=item.conn.source) or (
                        item.problem and first.problem
                    ):
                        first.where.append(where)
                    else:
                        first.notes.append(f"{where} has another definition; this is the first")
                    continue
                found[name] = item
    out = []
    for name, item in found.items():
        if item.conn.command == LAUNCHER or (item.conn.args[:2] == ("mcp", "run")):
            continue  # one of ours
        listed = find(name)
        if listed is not None:
            item.problem = f"it is in the catalog: mobile-harness mcp add {listed.name}"
        elif name in have:
            item.problem = "you already have a connection with this name"
        elif not NAME.match(name):
            item.problem = "its name has characters the other CLIs do not accept"
        out.append(item)
    return out


def save_secrets(found: Found) -> Connection:
    """Put the found secrets in the credential store; the connection keeps references."""
    conn = hidden(found)
    for field_name, value in found.secrets.items():
        credstore.put(f"{conn.name}/{field_name}", value)
    return conn


def forget_secrets(conn: Connection) -> list[str]:
    """Remove the connection's secrets from the store."""
    return [name for name in conn.secrets if credstore.delete(name)]
