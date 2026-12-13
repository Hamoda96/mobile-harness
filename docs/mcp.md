# MCP servers

MCP servers give agents extra tools, such as building an iOS app with clear errors or
searching the Kotlin documentation. Each agent CLI keeps its own list of servers in its
own format, so a server you add to one CLI is missing from the others.

mobile-harness keeps one definition per server and writes it into the project config of
every agent CLI the project allows:

| CLI | Project file | Notes |
|---|---|---|
| Claude Code | `.mcp.json` | `claude -p` loads it without asking; an interactive session asks you once. |
| Codex | `.codex/config.toml` | Codex reads it only in projects you trust. mobile-harness writes one marked block and leaves the rest of the file alone. |
| Antigravity | `.agents/mcp_config.json` | Tools from servers that are not configured run in Ask mode. |

Ticket trackers have their own page: [tickets.md](tickets.md). Other servers that are
not in the catalog are [connections](connections.md): import them once, then `mobile-harness mcp add <name>`
writes them for every CLI of a project the same way.

## What fits your project

`mobile-harness setup project` offers the core servers for your platforms, and adds them
when you say yes. `mobile-harness mcp` shows them at any time:

```text
Recommended for this project:
  MobileBuildMCP (Sentry, MIT): builds and tests iOS apps with clear errors; with your OK it also runs them on a simulator, taps through the UI and takes screenshots
    added for claude, codex, agy
Optional for this project:
  xcode (Apple): Xcode's own tools from the open Xcode: build, tests, issues, previews and documentation
    not added
```

## The catalog

| Server | From | Platforms | When |
|---|---|---|---|
| `MobileBuildMCP` | [getsentry/MobileBuildMCP](https://github.com/getsentry/MobileBuildMCP) (Sentry, MIT), formerly XcodeBuildMCP | iOS, on a Mac with Node.js | core |
| `agent-device` | [callstack/agent-device](https://github.com/callstack/agent-device) (Callstack, MIT) | Android, iOS, Kotlin Multiplatform, Flutter, React Native, with Node.js 22.12 or newer | core: [device tests](device-testing.md) |
| `mobile-harness` | mobile-harness itself (`mobile-harness mcp serve`) | every platform | added by `mobile-harness test-accounts add`: its one tool types a [test account](device-testing.md#logging-in-test-accounts)'s login for the tester |
| `xcode` | [Xcode's own MCP server](https://developer.apple.com/documentation/xcode/giving-external-agents-access-to-xcode) (`xcrun mcpbridge`, Apple) | iOS, Xcode 26.3 or newer | optional |
| `dart` | [the Dart and Flutter MCP server](https://github.com/dart-lang/ai/tree/main/pkgs/dart_mcp_server) (`dart mcp-server`, the Dart team), part of the Dart SDK 3.9 or newer | Flutter | core |
| `maestro` | [Maestro MCP](https://docs.maestro.dev/getting-started/maestro-mcp) (`maestro mcp`, mobile.dev) | Flutter, React Native, with Maestro installed | optional: the harness runs your [flows](device-testing.md#maestro-flows-the-regression-suite) itself |
| `expo-mcp` | [Expo MCP](https://docs.expo.dev/eas/ai/mcp/) (remote, OAuth, needs an Expo account) | React Native with Expo | optional |
| `kotlinlang` | [the Kotlin documentation server](https://github.com/Kotlin/kotlin-agent-skills#kotlin-documentation-mcp-server) (JetBrains) | Android, Kotlin Multiplatform | optional |
| `linear` | [Linear's MCP server](https://linear.app/docs/mcp) (remote, OAuth) | every platform: a ticket tracker | `mobile-harness tickets` |
| `atlassian` | [Atlassian Rovo MCP](https://github.com/atlassian/atlassian-mcp-server) (remote, OAuth), Jira and Confluence Cloud | every platform: a ticket tracker | `mobile-harness tickets` |

- Every server is pinned: `npx -y mobilebuildmcp@2.7.1 mcp`, `npx -y agent-device@0.22.4 mcp`,
  never `@latest`. A newer version comes with a new mobile-harness release, after its
  tools are reviewed again.
- Telemetry is off: MobileBuildMCP runs with `MOBILEBUILDMCP_SENTRY_DISABLED=true`, and
  agent-device with its update check off (`AGENT_DEVICE_NO_UPDATE_NOTIFIER=1`); it sends
  nothing else, and its paid cloud is not used.
- The names are the ones the publishers' own docs use (`MobileBuildMCP`, `xcode`,
  `kotlinlang`). A server you already added yourself, under that name or an old one such as
  `XcodeBuildMCP`, is found and left alone instead of being added twice.
- `kotlinlang` is a remote server: the agents' searches go to JetBrains.
- The `xcode` server needs Xcode open with the project, and Xcode > Settings >
  Intelligence > "Allow External Agents to Use Xcode Tools".
- Codex gets longer timeouts for builds (`tool_timeout_sec = 600`), as Sentry advises.

## Commands

```bash
mobile-harness mcp                       # the catalog for this project, and what is added
mobile-harness mcp add --recommended     # the core servers for your platforms
mobile-harness mcp add kotlinlang        # one server by name
mobile-harness mcp remove kotlinlang
mobile-harness mcp check                 # is everything still in place?
```

`add` and `remove` print the exact change to each file as a diff and ask first (`--yes`
skips the question). They wait until no task is open. When the Lead runs them for you,
the guard asks for your approval first. Start a new agent session afterwards: CLIs load
their MCP servers when a session starts.

## How your files are kept safe

- Only the CLIs in `privacy.allowed_providers` get the servers.
- A file mobile-harness cannot read safely (broken JSON or TOML, an unexpected shape, or a
  change that would leave Codex unable to read its config) is not touched, and you are
  told why.
- Your own servers and settings stay as they are. An entry you edit after it was added
  becomes yours: mobile-harness no longer changes or removes it.
- Before each change the old file is copied to `.mobile-harness/backups/mcp-<time>/`.
- A file mobile-harness creates stays on your computer (`.git/info/exclude`). A file your
  team keeps in git is changed like any other file, and you decide whether to commit it;
  `mcp add` says so first.
- `mcp remove`, and `mobile-harness uninstall`, take out only what mobile-harness added.
  A file it created is deleted again; your own file is given back as it was, byte for
  byte, when nothing else changed in it.
- Doctor reports a server that another tool removed from a file, for example after an
  update of another agent kit rewrote `.agents/mcp_config.json`.

## What the guard does with MCP tools

The guard checks every MCP tool call in all three CLIs, whatever the server:

- **Devices and simulators ask first.** Installing, launching, tapping, typing,
  screenshots, UI snapshots, erasing a simulator, attaching a debugger: agents use a
  device or a simulator only when you ask (the same rule as `adb` and `simctl`). Building
  and running unit tests do not ask.
- **Read-only roles only read.** The Planner and QA may use tools that list, read or
  search (simulators, schemes, build settings, the docs). Anything else is refused.
- **Changes elsewhere ask first.** For servers outside the catalog, a tool that creates,
  updates, deletes, sends, posts or merges (a ticket, a message, a pull request) asks
  you, and so does anything that deploys, publishes, uploads or installs software. For
  the ticket trackers in the catalog, every tool that does not only read asks.
- **Files follow the file rules.** A tool that writes a file, such as Xcode's
  `XcodeWrite`, gets the same checks as an agent's own edits: no secrets, no guard
  files, no `project.pbxproj` by hand, nothing for read-only roles.
- **The harness's own tool is the tester's.** `fill_test_account` works only for the
  device tester, during its device test; everyone else is refused.
- **Catalog tools are known by name.** Every tool of the pinned MobileBuildMCP and
  agent-device versions, of the Dart server and of Maestro's is listed as read, build,
  device or ask. The Dart server's `pub` tool asks (a new package needs your OK), and so
  do Maestro Cloud's tools. For other servers the guard reads the words of
  the tool's name, and when in doubt it does not count a tool as read-only.

Antigravity calls most MCP tools through one tool, `call_mcp_tool`, with the server and
tool in its arguments; the guard reads those, so the rules are the same in every CLI.

When the Planner, Implementer and QA run on Claude Code, they may use the safe tools of
the catalog servers without a prompt: reading tools for every role, and build and test
tools for the Implementer. Device tools are never on that list, and neither are the
ticket trackers: the Lead reads the ticket and gives the team its text.

Outside a device test, each device action asks on its own. A [device test](device-testing.md)
you ask for covers its tester agent's taps, screenshots and recordings, and nothing else:
removing an app, wiping its data, installing anything, and saving a file outside the
test's evidence folder are still refused.
