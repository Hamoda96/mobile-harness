# Architecture

mobile-harness is a small Python program with no runtime dependencies. The agent CLIs
do the thinking; mobile-harness owns the process: state, snapshots, checks, evidence,
fallback and safety.

```mermaid
flowchart TB
    You([You]) <--> Lead[Lead agent<br/>Claude Code, Codex or Antigravity]
    Lead -->|mobile-harness task ...| CLI[CLI]
    CLI --> Flow[Task flow]
    Flow --> Store[(Task store<br/>.mobile-harness/tasks)]
    Flow --> Snap[Snapshots<br/>temporary git index]
    Flow --> Runner[Role runner<br/>fallback + ledger]
    Runner --> P1[claude -p]
    Runner --> P2[codex exec]
    Runner --> P3[agy -p]
    Flow --> Gates[Gates]
    Gates --> Gradle[Platform checks<br/>Gradle]
    Gates --> Det[Detectors]
    P1 & P2 & P3 -.every tool call.-> Guard[Guard hook]
    Lead -.every tool call.-> Guard
    Guard --> Approvals[(Approvals)]
```

## Components

| Module | Responsibility |
|---|---|
| `cli.py` | Every command. Plain text output, `--json` for tools. |
| `core/flow.py` | The task flow: start, plan, implement, check, QA, the pipeline, the background runner, and your decisions. |
| `core/tasks.py` | Task data, the state machine and its guards, the task store. |
| `core/snapshot.py` | Snapshots with a temporary index, diffs, and the rollback that only touches the agents' files. |
| `core/approvals.py` | One-time approvals: request, grant, consume. |
| `core/ledger.py` | Every agent run with its tokens, cost and duration. |
| `core/lessons.py` | Problems that come back in two tasks or more, as suggested project rules with a review date (`mobile-harness lessons`). |
| `core/scenario.py` | Each finished task's scenario and problems, from what the task kept (`mobile-harness scenarios`, `mobile-harness problems`). |
| `core/lead_usage.py` | What the Lead's own Claude Code session spent while a task was open, from the token counts in its transcripts. |
| `core/board.py` | The project's task board: cards, imports from a tracker, and the card that follows a task (`mobile-harness board`). |
| `core/metrics.py` | What each finished task cost and how often the work came back (`mobile-harness metrics`). |
| `core/report.py` | Questions, plans and the review pack, as text. |
| `core/device_session.py`, `core/evidence.py` | A device test's permission for its tester agent, and the core's own check of its screenshots and videos. |
| `providers/` | One adapter per CLI: the command, the output parser, error classification, fallback and cooldowns, the models each CLI offers, and the agy quota check. |
| `guard/` | The policy (allow, ask, deny), the shell command parser, what each MCP tool does (`mcp_rules.py`), and the hook protocol of each CLI. |
| `detectors/` | Diff-based checks that cost no tokens. |
| `platforms/` | Platform detection, and one adapter per platform: `android/`, `ios/`, `kmp.py`, `flutter/` and `react_native/` (project model, what a change reaches, the checks and their output parsing, the library stack, doctor). `app_device.py` builds and installs Flutter and React Native apps on a device, `maestro.py` runs the `.maestro/` regression flows, and `quiet.py` turns the mobile tools' analytics off. |
| `rules/` | The Lead's instructions and the role prompts, and the files they are written to. |
| `setup/`, `doctor.py`, `scan.py` | Setup questions, health checks, and the project summary agents read first (`understanding.md`). |
| `architecture/` | The architecture profiles of each platform, the detectors that match code to them, and the rules agents get. |
| `sources.py` | Reads a project's source files once, skipping build output, dependencies, tests and generated code. |
| `conventions.py` | The commit style, ticket keys, branch prefixes and templates, and the suggested commit message. |
| `coexist.py` | Other agent setups in the project, and pausing the older Android kit's agy hooks. |
| `skills/` | The catalog of reviewed agent skills, their hash check, the content review and the installer. |
| `codemap.py` | The code map: installing Graphify, building and updating the map with no AI, the lookups agents run, and what each role is told about it. |
| `testaccounts.py`, `mcp/server.py` | Test accounts (passwords in the credential store), and the harness's own MCP server, whose tool types a test account's login for the device tester. |
| `lsp.py` | Claude Code's official language-server plugins: which fit a platform, installing them for one project, and whether each server is installed. |
| `mcp/` | The catalog of MCP servers, writing one definition into each CLI's project config, your own servers (`connections.py`), the stdio-to-HTTP bridge (`bridge.py`) and a small client that checks a server (`client.py`). |
| `credstore.py` | Secrets in the system's credential store: the macOS keychain, the Secret Service, or the Windows Credential Manager. |
| `tickets.py` | Where a project's tickets are, which server reads them, the ticket language and style, and the Lead's ticket rules. |
| `accounts.py` | GitHub accounts: each project's commit identity, SSH key or token helper, in its own git config. |
| `redact.py`, `debuglog.py` | Secret masking, and the local debug log. |
| `evals/` | Golden tasks (`spec.py`), fresh fixture copies (`app.py`), gate evals with no agents (`gates.py`), agent evals with parts turned off (`runner.py`) and their tables (`report.py`). The tasks and fixture apps are in the repository's `evals/` folder. |

## Files on disk

Per project, in `.mobile-harness/` (hidden from git through `.git/info/exclude`):

```text
.mobile-harness/
  project.toml          project settings
  rules.md              rules you approved
  understanding.md      the project summary from `scan`
  history.md            one line per finished task
  usage.jsonl           every agent run: tokens, cost, duration
  metrics.jsonl         every finished task: tokens, QA and check failures, sent back, time
  scenarios/<task>.md   every finished task, told as a story (`mobile-harness scenarios`)
  problems.jsonl        every problem in every finished task (`mobile-harness problems`)
  PROBLEMS.md           a summary of problems.jsonl, rewritten when a task ends
  board.json            the task board
  approvals/            pending and granted approvals
  mcp.json              the MCP servers mobile-harness added, per CLI
  account.json          the GitHub account in use, and the git settings it replaced
  backups/              each config file as it was before an MCP or account change
  map/                  the code map (Graphify's graph.json), when it is on
  debug/                daily debug log (secrets removed), kept 14 days
  runs/<task>/<role>-N/ working files of each agent call (a tester's evidence/ too)
  device-session.json   only while an agent's device test runs
  test-accounts.json    test accounts: names, user names, notes (passwords: keychain)
  tasks/active/<task>/  the open task: task.json, request.md, plan.json, qa.json,
                        device-test.json, evidence/ ...
  tasks/done/<task>/    finished tasks (removed after a push)
```

Per machine, in `~/.mobile-harness/` (or `$MOBILE_HARNESS_HOME`):

```text
~/.mobile-harness/
  config.toml           global settings
  state/providers.json  which providers are resting, and until when
  state/models.json     the models each CLI offered, asked again after a week
  state/locks/          the build lock and the device locks, shared by all projects
```

## Running the team in the background

An agent turn can take many minutes, longer than the Lead's own tool calls are allowed
to run. So the Lead starts the team with `mobile-harness task run --background` and
then waits with `mobile-harness task status --wait 480`, as often as needed.

The background runner is a detached `python -m mobile_harness task run`. It writes its
process id to `runner.json`, so only one runner works on a task, `status` knows whether
the team is still working, and `cancel` or `rollback` can stop it together with the
agent it started.

## One agent call

1. The flow renders the role's prompt from `rules/templates/<role>.md`, with the plan,
   the project rules and the project summary.
2. The role runner picks the first provider that is allowed, installed and not resting.
3. The provider adapter starts the CLI with a strict JSON schema for the answer, in
   read-only mode for the Planner and QA, and with `MOBILE_HARNESS_ROLE` set so the
   guard knows who is acting.
4. The answer is validated against the schema. A malformed answer gets one retry in the
   same session; then the call fails closed.
5. Usage is recorded in the ledger. Limits and outages move the role to the next provider.

## Design rules

- Code, not prompts, enforces the process.
- Nothing is committed, pushed or sent without you.
- Fail closed: bad input to the guard, or a bad answer from an agent, stops the action.
- No telemetry, no network calls of our own.
