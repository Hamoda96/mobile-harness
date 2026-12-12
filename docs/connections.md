# Connections: your own MCP servers

You may already use MCP servers that are not in the catalog: a ticket tracker such as
Zoho Sprints or YouTrack, a design tool, an internal API. Most people set each one up in
one agent CLI only, so the other CLIs cannot use it.

A connection is one definition of such a server, kept on your computer. Any project can
add it to all of its agent CLIs at once:

```bash
mobile-harness connections import    # bring in the servers your CLIs already have
mobile-harness mcp add zoho          # in a project: write it for Claude Code, Codex and agy
```

## Importing what you already have

`mobile-harness setup global` offers this, and `mobile-harness connections import` does it
at any time. It reads the servers you added for every project in each CLI:

| CLI | File |
|---|---|
| Claude Code | `~/.claude.json` (user scope, and the current project's local scope) |
| Codex | `~/.codex/config.toml` (or `$CODEX_HOME/config.toml`) |
| Antigravity | `~/.gemini/config/mcp_config.json` |

The same server found in two CLIs is imported once. `${VAR}` values are read from your
terminal, Codex's `bearer_token_env_var` and `env_http_headers` become headers, and a
server that ran through `npx mcp-remote <url>` becomes a direct remote connection.
Some servers cannot be imported, and the import says why: a server that is turned off,
one that uses the older SSE transport (Codex and Antigravity cannot use it), one whose
headers come from a helper command, or one with the name of a catalog server (add that
one with `mobile-harness mcp add`).

Your CLIs' own settings are not changed. If a secret was in plain text there, the import
says so, and you can remove it there once your projects use the connection.

## Secrets go to your credential store

Values that look like credentials are moved to your system's credential store, and the
connection keeps only a reference such as `secret:zoho/url`:

- tokens, keys and passwords in environment variables and arguments;
- `Authorization`, API key and cookie headers;
- URLs with a password, a key in the query, or a key in the path (a Zoho MCP URL is one).

| System | Store |
|---|---|
| macOS | the login keychain (`security`; the value goes through stdin, never the command line) |
| Linux | the Secret Service, such as GNOME Keyring or KWallet (`secret-tool`) |
| Windows | the Credential Manager |

A value can also be `env:<VAR>`, read from the environment when the server starts.

## How the agent CLIs start a connection

A connection with no secrets is written to each CLI as it is. A remote server that signs
in with OAuth, such as Notion, signs in through each CLI: `/mcp` in Claude Code and
Antigravity, and `codex mcp login <name>` in Codex.

A connection with a secret is written as:

```json
{ "command": "mobile-harness", "args": ["mcp", "run", "zoho"] }
```

When a CLI starts it, `mobile-harness mcp run zoho` reads the secret from the store:

- a **local** server starts with the secret in its own environment;
- a **remote** server is reached through a small bridge in the same process. The bridge
  speaks MCP over stdio to the CLI and Streamable HTTP to the server, with the session id,
  the protocol version header, answers as JSON or server-sent events, and one new session
  when the server forgets the old one. The URL and the headers never reach a file, a
  command line or a log. An error says what failed without the secret in it.

`mobile-harness` must be on your PATH (pipx puts it there). Doctor checks it.

## Commands

| Command | What it does |
|---|---|
| `connections list` | Your connections, their secrets, and which CLIs of this project use them. |
| `connections import [names] [--yes]` | Imports servers from your CLIs (asks for each, unless `--yes`). |
| `connections add <name> --url <url>` | Adds a remote server. `--url -` lets you type the URL hidden; `--header "Name: value"`, or `--header Name` to type its value hidden. |
| `connections add <name> --run "<command>"` | Adds a local server. `--env KEY=value`, `--secret-env KEY` (typed hidden). |
| `connections secret <secret>` | Replaces a secret, typed hidden, for example after you rotate a token. |
| `connections check [names]` | Starts each server, and lists its tools. |
| `connections remove <names>` | Removes connections and their secrets (not while this project uses them). |
| `mcp add <name>` / `mcp remove <name>` | Adds a connection to this project's CLIs, or takes it out. |

`mobile-harness setup project` asks which of your connections the project uses. None is
on by default: each project chooses, and only for the CLIs the project allows.

## What the guard does

- Agents cannot import, add, remove or change connections, or run `mcp run`
  themselves: secrets are typed only in your own terminal.
- Agents cannot read the CLIs' own settings files (`~/.claude.json`,
  `~/.codex/config.toml`, `~/.gemini/config/mcp_config.json`), another program's
  environment (`ps eww`, `/proc/<pid>/environ`), or the store.
- Tools of your connections that only read (get, list, search...) are free. Every other
  tool asks you first: it could change a ticket, send a message or edit a record. The
  Planner and QA may only read.

## Settings

```toml
# ~/.mobile-harness/config.toml
[connections.zoho]
transport = "http"
url = "secret:zoho/url"
source = "codex"

[connections.github]
transport = "stdio"
command = "npx"
args = ["-y", "@modelcontextprotocol/server-github"]
source = "claude"

[connections.github.env]
GITHUB_PERSONAL_ACCESS_TOKEN = "secret:github/env/GITHUB_PERSONAL_ACCESS_TOKEN"
```
