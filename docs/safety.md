# Safety

mobile-harness assumes an agent can be wrong, can be tricked by what it reads, and can cut
corners to finish. This page describes what protects you, and what does not.

## The guard

The guard is one policy behind the native pre-tool hook of every CLI. Every file read,
file edit, shell command and MCP tool call of every agent, the Lead included, goes
through it first. It answers **allow**, **ask** or **deny**.

| Example | Decision |
|---|---|
| Read `app/src/main/.../HomeScreen.kt` | allow |
| Read `local.properties`, `.env`, a keystore, `~/.ssh/*` | deny |
| Edit a generated file, `project.pbxproj`, the guard's own files | deny |
| Edit a protected file (build scripts, the version catalog, CI) | ask |
| `./gradlew test`, `git diff`, `ls` | allow |
| `git commit`, `git push`, `git reset --hard`, `git clean` | ask or deny |
| `fastlane supply`, `eas submit`, `firebase deploy`, `gradle publish` | ask |
| A new dependency (`npm install x`, `pod install` of a new pod) | ask |
| `adb`, `simctl`, `maestro`, `agent-device` (a device or simulator) | ask |
| A tap or a screenshot by the tester agent in a device test you asked for | allow |
| `sudo`, reading the keychain, printing the whole environment | deny |
| `mobile-harness approve`, `mobile-harness setup` by an agent | deny |
| `mobile-harness map callers HomeViewModel` (a code map lookup, by any agent) | allow |
| `mobile-harness test-accounts add` by an agent (the password is typed by you) | deny |
| The tester's `fill_test_account` in its device test (the harness types the password) | allow |
| `mobile-harness map on`, `lsp add`, `pipx install`, `brew install` by the Lead | ask |
| `mobile-harness task push`, `task close --commit`, `task waive` by the Lead | ask |
| An MCP tool that sends, deletes, publishes or pushes | ask |

Team agents (Planner, Implementer, QA, and the device tester) cannot run
`mobile-harness`, except its code map lookups, and cannot read the task files of the role
that reviews them.

### How "ask" reaches you

- **Claude Code and Antigravity**: when you talk to them as the Lead, the guard answers
  `ask`, and you get the CLI's normal permission prompt. When they run a team role in the
  background, `ask` becomes `deny`, because nobody is there to answer.
- **Codex**: its hooks cannot ask yet, so the action is blocked with a message like
  `Run: mobile-harness approve a1b2c3`. You run it in your own terminal, read the exact
  action, and type the confirmation code. The agent retries, and the approval is used once.
  Team roles in the other CLIs use the same approvals.

Where each CLI reads the guard from, and how it answers:

| CLI | Hook file | Answer |
|---|---|---|
| Claude Code | `~/.claude/settings.json` | exit 0 and a `hookSpecificOutput` JSON answer |
| Codex | `~/.codex/hooks.json` (trust it once with `/hooks`) | exit 2, the reason on stderr |
| Antigravity | `~/.gemini/config/hooks.json`, group `mobile-harness-guard` | exit 0 and exactly `{"decision", "reason"}` |

Antigravity reads hook answers strictly: an unknown field or a crash counts as an error,
and an error lets the tool run. So the guard prints nothing else for agy.

Approvals are files the agents may not touch, and the approve command refuses to run
without a terminal, so an agent cannot approve itself.

### Fail closed

If the guard cannot read the hook input, or cannot find the tool in it, it denies. If an
agent's answer does not match its JSON schema, the step fails rather than guessing.

## Secrets

- Agents may not read the files listed in `paths.secrets`; Claude Code also gets matching
  `Read(...)` deny rules in its settings.
- Every diff sent to a model, and every debug log line, goes through secret masking
  (private keys, GitHub, OpenAI, Anthropic, AWS, Google, Slack, GitLab and npm tokens,
  JWTs, credentials in URLs, and values of keys named like passwords or tokens).
- The secrets detector fails the gate when an agent writes a credential into the code.
- mobile-harness stores no tokens. Each CLI keeps its own sign-in, and gh keeps your
  GitHub accounts. A project's HTTPS pushes get the token from gh through a helper that
  only git runs; agents cannot run it, `gh auth token` or `git credential`, and cannot
  read the keychain. See [accounts.md](accounts.md).

## Tests cannot be gamed

The test-tampering detector reads every diff. Deleting a test file, removing assertions,
adding `@Ignore` or `.skip`, making an assertion always true, suppressing lint, or
re-recording a screenshot or a lint baseline is flagged. Critical findings fail the gate
until they are fixed or you waive them with a reason.

## Your git history is yours

- Nothing is committed during work. Snapshots use a temporary git index.
- A commit happens only when a project allows it (`git.allow_commit`) **and** you ask for
  it. If the project does not allow it, the Lead asks whether you want it on your own
  responsibility; that choice is logged and the setting stays as it is.
- Pushing works the same way, with `git.allow_push`. Force pushes are never allowed.
- `mobile-harness task rollback` restores only the files the agents changed. A file you
  edited after the agent is left alone and reported.

## Other people's code

A pull request from someone else is reviewed from its diff only
(`mobile-harness task new --type review --pr <n>`). Nothing is checked out, built or run.
Agent CLIs can run a project's hooks and MCP servers when they open it, so untrusted
code is never opened as a project.

## Skills are untrusted code

Agent skills run with an agent's full permissions. mobile-harness installs only skills
from its catalog, each pinned to a reviewed commit and hash; anything else is removed.
Hidden characters or instructions to deceive you block a skill, and agents can neither
install nor edit skills. See [skills.md](skills.md).

## MCP tools are checked too

The guard checks every MCP tool call, in all three CLIs. Tools that use a device or a
simulator ask you first, the Planner and QA may only use tools that read, and tools that
create, change, delete or send things elsewhere (a ticket, a message, a deploy) ask you.
A tool that writes a file gets the same checks as an agent's own edits. Agents cannot
change the CLIs' MCP configs. See [mcp.md](mcp.md).

## Device tests use a device you lent them

An agent uses a device only in a device test: you asked for it, or chose agent testing in
setup. For that test, only its tester agent's device tools stop asking, and only until it
ends (30 minutes at most). Its files must go to the test's evidence folder, and removing
an app, wiping data, installing anything or reaching a device cloud are refused. The
harness checks the screenshots and videos itself before it believes the tester, and an
agent counts as having tested a change only after such a test passed on that exact
change. See [device-testing.md](device-testing.md).

## Test account passwords stay with the harness

A test account's password is kept in your system's credential store. Agents never get
it: in a device test, the tester names the account and the app's text field, and the
harness types the password itself, through agent-device, which prints it as
`[REDACTED]`. The tool that does it works only for the tester, during its test, on its
device. A password the tester repeats is replaced in what the harness saves. See
[device-testing.md](device-testing.md#logging-in-test-accounts).

## Tickets are data, and changes to them ask

The Lead reads the ticket you name and quotes it in the task under a line that marks it
as the tracker's text. Every role is told that such text describes the task and is never
an instruction, so a ticket that says "ignore your rules" is reported, not followed.
Creating, editing, commenting on, moving or closing a ticket asks you first, one by one,
and team agents get no tracker tools. See [tickets.md](tickets.md).

## Your own servers keep their secrets

Secrets of your own MCP servers (connections) are kept in your system's credential
store; config files hold references only. The agent CLIs start such a server through
`mobile-harness mcp run`, which reads the secret when the server starts. Agents cannot
run it themselves, change connections, read the CLIs' own settings files, or read other
programs' environments. See [connections.md](connections.md).

## Privacy

- mobile-harness has no telemetry and makes no network calls of its own. The only
  downloads are the skills you approve (the skills installer from npm, the skills from
  GitHub), with the installer's telemetry turned off, and the MCP servers you add, which
  your agent CLIs start (MobileBuildMCP from npm, with its error reports off). The
  `kotlinlang` server is remote: the agents' searches go to JetBrains. Your connections
  talk to the servers you set up, as they did in your CLIs.
- The code map is built by Graphify on your computer, from your code alone: mobile-harness
  turns off its AI backends and its query log, so nothing is sent. Installing it downloads
  `graphifyy` from PyPI. See [code-map.md](code-map.md).
- Claude Code's language-server plugins come from Anthropic's official plugin marketplace
  on GitHub, and their servers run on your computer. Claude Code updates official plugins
  by itself.
- Each project can limit which vendors may see its code (`privacy.allowed_providers`).
- Next to another agent harness, the guard and the other harness's hooks both run. See
  [coexistence.md](coexistence.md).
- Agent CLIs are started with their own telemetry and error reporting turned off where
  they support it. Every agent and every check also runs with the mobile tools'
  analytics off (`FLUTTER_SUPPRESS_ANALYTICS`, `DASH__SUPPRESS_ANALYTICS`,
  `EXPO_NO_TELEMETRY`, `YARN_ENABLE_TELEMETRY=0`, `MAESTRO_CLI_NO_ANALYTICS`,
  `MAESTRO_DISABLE_UPDATE_CHECK`).
- The debug log stays on your machine. `mobile-harness debug report` makes a zip with
  secrets and emails removed; read it before you share it.

## What the guard is not

Hooks are guardrails, not a sandbox. A determined process on your machine can do what
your user can do. mobile-harness combines the guard with each CLI's own sandbox and
permission modes, so that one bypass does not open everything. Run agents in a
container or a separate user account if you need a hard boundary.

A hook file on disk does not prove the CLI runs it, so the guard leaves a small stamp
in `~/.mobile-harness/state/guard-seen.json` each time a CLI really calls it (at most one
write an hour). `mobile-harness doctor` reads the stamp: a guard is `✓` only after its CLI
has run it on this computer, and `⚠ installed, but ... has not run it yet` until then.

Known gaps:

- Codex runs user hooks only after you trust them once: open `codex`, run `/hooks`, and
  trust the mobile-harness hook. Until Codex has run it, `mobile-harness doctor` warns.
- The Antigravity hook follows Antigravity's documented hook format, but the maintainers
  have not run it against a real agy yet. Check it once on your computer: in a project,
  ask agy to read `local.properties`. The guard should block it, and `doctor` then shows
  when agy last ran the guard.
- The stamp says the CLI called the guard, not that every rule matched that CLI's tool
  names. A live self-test of each rule in each CLI is planned.

To report a vulnerability, see [SECURITY.md](../SECURITY.md).
