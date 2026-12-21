# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Changed
- The guard treats the project's ticket server, and any server named after a tracker, like
  your own connections: every tool that does more than read asks you first.
- In the office, a Claude Code Lead can read tickets from the project's tracker servers.
- A medium task always stops with a plan for you to approve, in every efficiency mode.
  `fast` mode used to send medium tasks straight to the Implementer.
- A risk always gets QA. A detector's risk finding (a new permission, a migration, a
  second library for the same job) is now recorded on a task of any size, and the task
  cannot reach review without QA, `fast` mode included. Before, a small task that a risk
  raised to medium still skipped QA in `fast` mode.
- A small task that touches more than six files grows to medium and gets QA: the size the
  Lead gave is a guess, the files the change touched are a fact.
- `mobile-harness doctor` counts warnings in its last line and no longer says "All good"
  above them.
- `mobile-harness doctor` shows a CLI's guard as working only after that CLI has really
  run it. The guard stamps `~/.mobile-harness/state/guard-seen.json` when a CLI calls it;
  the Codex and Antigravity warnings clear on their own after the first real call, and
  Claude Code's guard warns until then too.
- `mobile-harness task status` leaves the spend lines out while the team is working, so
  the Lead's polling adds less to its context. They are shown when the team stops.
- The default `efficiency.mode` in the README matches the code (`balanced`).

### Added
- Task board: every project has Backlog, To do, In progress and Done in the virtual office.
  Add and drag cards, ask the Lead to add or move them, and give a card to the team with
  Start: it follows the task to Done. **Import tasks** has the Lead bring your tickets from
  Zoho Sprints, Linear, Jira or another tracker; importing again updates the same cards and
  never changes the tracker. `mobile-harness board` does the same in the terminal, and
  `mobile-harness task new --card B3` links a task to its card. See docs/board.md.
- The Lead's spend: with Claude Code as the Lead, each finished task records what the
  Lead's own session spent while it was open (`lead_tokens` in `metrics.jsonl`), read from
  the token counts in Claude Code's transcripts for this project, leaving out the team's
  sessions. `mobile-harness metrics` and the scenario show it next to the team's tokens.
- Lessons: when a task closes, a problem seen in two of the last 20 tasks (a gate that
  failed for the same reason, plans that missed acceptance criteria, failed reviews,
  changes asked for after review) comes back as one suggested project rule. The Lead asks
  you; `mobile-harness lessons add <key>` saves it with its evidence, the date and a review
  date 90 days later. `mobile-harness lessons` lists suggestions, advice, and each saved
  lesson's effect (tasks since, and whether its problem came back); `mobile-harness
  lessons keep <key>` keeps a rule whose review is due.
- Step-up routing: when a fix fails the checks again or QA fails the change, the
  Implementer's next try uses the next stronger model on the provider's ladder that the
  allowed list has (Claude Code: haiku, sonnet, opus, fable), or more effort when there is
  none. A model the user chose is kept. Every step is saved with its reason and shown in
  the review pack and the scenario. `router.step_up` turns it off; `router.ladder.<provider>`
  sets a ladder for Codex and Antigravity.
- Architecture gate: a new import that crosses a layer the wrong way fails the gates for
  zero tokens. A screen or ViewModel may not import a network or storage library
  (Retrofit, Room, Alamofire, `dio`, `axios` and others) and a domain file may not import
  the UI or the platform (`android.*`, SwiftUI, `package:flutter`, `react-native`). Only
  lines the change adds are read, so existing code is the baseline. Critical when you
  picked an architecture profile for that platform, a warning otherwise.
- Scenarios: when a task ends, `.mobile-harness/scenarios/<task>.md` tells what happened,
  from your request to the outcome: questions and answers, the approved plan, every agent
  run with its CLI, model, result and tokens, checks, reviews, problems and a timeline.
  `mobile-harness scenarios` lists them with their outcome (done first time, done after
  rework, stopped); `mobile-harness scenarios <task>` shows one, the open task included.
- Problems: every failed check, failed review, change request, plan change, stop, failed
  agent run, waiver and same-vendor review is appended to `.mobile-harness/problems.jsonl`
  with the role, CLI, model and where the fix belongs, and summed up in `PROBLEMS.md`.
  `mobile-harness problems` shows the totals. Both files outlive the task folder.
- CI runs the desktop app's type check and tests on every pull request.

### Fixed
- Each QA review is saved in its own `qa-N.json`. A review after a change request used to
  overwrite the previous one.

## [1.0.0rc2] - 2026-12-16

### Added
- The virtual office: `harness ui` in the browser, and a desktop app for macOS, Windows
  and Linux, with a 2D studio floor, per-agent channels, one-click role and account
  switching, a native folder picker and optional voice input. See [docs/ui.md](docs/ui.md).
- Token efficiency modes: `auto`, `fast`, `balanced` and `thorough`.

## [1.0.0rc1] - 2026-12-13

The first release candidate: everything planned through v1.0. The core and all three
providers; Android, iOS, Kotlin Multiplatform, Flutter and React Native; and the evals.
Before 1.0.0 it is tried on a real app and the agent evals are run and published.

### Added
- A quickstart for each platform: what to have ready, what setup asks, and the first tasks.
- Evals: golden tasks on three fixture apps in `evals/` (Android Compose, Flutter, React
  Native, each with English and Arabic), with hidden acceptance tests, known bad changes and
  a good change. `mobile-harness eval gates` runs the zero-token checks on them (no
  tokens); `eval run` runs the real team with variants that turn parts off (`team`, `solo`,
  `bare`, `no-planner`, `no-qa`, `no-checks`, `no-skills`, `no-map`); `eval report` makes
  the tables. Gate results so far: Flutter and React Native caught 12 of 12, passed 4 of 4.
- `mobile-harness metrics`: tokens (by provider and role), QA and check failures, work sent
  back after it was ready, and minutes for every finished task, kept in
  `.mobile-harness/metrics.jsonl`.
- `eval.off` (for eval runs only): the parts of the team a task runs without, fixed on the
  task when it starts and allowed by the state machine only then.
- Project foundation: README, license, security policy and contribution guide.
- The task flow: one active task per project, sizes S/M/L, types feature, bugfix,
  upgrade, review and question, enforced by a state machine with receipts bound to
  snapshot hashes.
- Snapshots with a temporary git index; rollback that only touches the agents' files.
- Providers for Claude Code, Codex and Antigravity with strict JSON answers, error
  classification, cooldowns and fallback to the next allowed vendor.
- The background runner, `task status --wait`, retries, budgets and limits.
- Blind, cross-vendor QA with PASS, CONCERNS, FAIL and WAIVED verdicts, and the review pack.
- The guard: one allow/ask/deny policy behind native hooks in all three CLIs, with
  one-time approvals given in your own terminal.
- Zero-token detectors: test tampering, secrets, store impact, data migrations, stack
  lock, hardcoded text, theme colours, RTL and translations.
- Android: project model, impacted-module Gradle checks, output parsing, doctor checks.
- Setup (global and per project), doctor, scan, project rules, config and debug commands.
- Docs: concepts, architecture, safety, configuration and the Android guide.
- Coexistence with other agent setups: setup and `mobile-harness coexist` find the older
  android-agent-harness kit, rules for other tools, and project settings that reach the
  team. Next to the kit you can leave agy out of the project, or pause the kit's agy hooks
  (undone by `coexist resume` and `uninstall`). Doctor explains what blocks agy and when
  to run `rules sync` after a kit update.
- Every role is told to ignore other tools' task workflows in AGENTS.md and GEMINI.md.
- Architecture profiles for Android, Kotlin Multiplatform, iOS, Flutter and React Native,
  each with folders, rules for agents and its sources. Setup detects the project's pattern
  (clean, mixed, other, new or unclear) and asks once which one new code follows. The
  Planner, Implementer and QA get the chosen rules; `mobile-harness architecture` shows them.
- A richer project understanding file with [confirmed], [detected] and [unsure] tags:
  architecture notes, the library stack, design system, code generation, the database and
  its migrations, and the project's commit, branch and pull request conventions.
- The review pack suggests a commit message in the project's own style.
- Models: setup reads what each CLI offers (Claude aliases, `codex debug models`,
  `agy models`), sets defaults per role and size, and an allowed list per provider. The
  Lead may pick a model for one task from that list with a reason
  (`mobile-harness task model`); a model outside it needs the user's approval.
  `mobile-harness models [refresh]` shows them.
- Antigravity's quota is checked with `agy usage --json` before each agy run; a used-up
  model group moves the role to the next provider without a wasted turn. Doctor shows it.
- Edits outside the team are noticed before each step. The user keeps them in the task
  (`mobile-harness task include-edits`: checked, reviewed, committed, never rolled back)
  or undoes them.
- The Lead sees a short reminder of its rules each time it is about to talk to the user.
- Android code style: ktlint, kotlinter, detekt and Spotless are found in module builds,
  the root build and convention plugins, and run on the changed modules. Only problems in
  the changed files go back to the Implementer; old ones are a note in the review pack.
  Android Lint follows the same rule.
- Android screenshot tests (Roborazzi, Paparazzi, Compose Preview Screenshot Testing) run
  in verify mode when UI files change. Differences are shown to you and QA; agents never
  record new screenshots.
- Android smoke launch (opt-in): after the checks pass, install the app, open it and look
  for a crash, with zero tokens. A crash goes back to the Implementer with its stack trace.
- Android crash capture (opt-in): the app's crashes while you test a finished change are
  read from the device and shown in the report.
- iOS: the Xcode project is read without Xcode (targets and their files, classic groups
  and synchronized folders, target dependencies, shared schemes, test plans, local Swift
  packages, XcodeGen and Tuist). On a Mac, the checks build the scheme on a simulator and
  run only the test targets a change can affect, with problems from the result bundle;
  SwiftLint runs on the changed files. Off a Mac they are skipped and the report says so.
- iOS detectors: a broken project file, a new source file no target builds, missing
  translations in String Catalogs and `.strings` files, minimum iOS version changes.
- Snapshot tests switched to record mode are flagged on every platform.
- Doctor checks Xcode, the simulator, the scheme, SwiftLint and the project generator, and
  suggests synchronized folders. Setup asks which scheme the checks use.
- iOS smoke launch (opt-in): after the iOS checks pass, build the app for the simulator,
  install it, open it and look for its crash report, with zero tokens. A crash goes back to
  the Implementer with the reason and the crashed thread.
- iOS crash capture (opt-in): the app's simulator crash reports while you test a finished
  change are shown in the report, with the reason and the first line of your own code.
- Kotlin Multiplatform: each shared module's targets are read from its build file, or
  from its source set folders when a convention plugin declares them (including the
  Android-KMP library plugin). A change is compiled and tested on the targets its source
  sets reach; modules that use it are compiled for the same platforms. Apple targets build
  on a Mac; elsewhere the review pack and QA are told which were not compiled. A guessed
  task name Gradle does not know is skipped with a note.
- KMP detector: a new `expect` without an `actual` for every target it reaches is critical.
- When shared Kotlin code that reaches Apple targets changes and the Xcode app builds the
  shared framework, the iOS checks build the app too.
- Doctor lists the shared modules and their targets, and says what needs a Mac.
- Agent skills: a catalog of official and well-known skills for Android, iOS and Kotlin
  Multiplatform (Google's android/skills, JetBrains' Kotlin skills, Paul Hudson's Swift
  skills), each pinned to a reviewed commit and content hash. Setup offers the ones that fit
  the project; `mobile-harness skills` lists, adds, updates, removes and checks them. They
  are installed with the pinned skills CLI with telemetry off, hash-checked, reviewed for
  hidden text, and kept out of git on your computer.
- Each role's prompt names the installed skills that help it; AGENTS.md says skills never
  outrank the team rules.
- MCP servers: a catalog of official servers (MobileBuildMCP for iOS, pinned to 2.7.1 with
  its Sentry reports off; Xcode's own `xcrun mcpbridge`; the Kotlin documentation server).
  Setup offers the core ones; `mobile-harness mcp` lists, adds, removes and checks them.
  One definition is written for every allowed CLI (`.mcp.json`, a marked block in
  `.codex/config.toml`, `.agents/mcp_config.json`), shown as a diff first, with a backup,
  your own servers untouched, and your files given back as they were on removal.
- Doctor reports MCP servers that another tool removed, Codex projects that are not
  trusted yet, and core servers that are not added.
- Team agents on Claude Code may use the safe tools of catalog servers without a prompt:
  reading tools for every role, build and test tools for the Implementer.
- GitHub accounts: `mobile-harness account` keeps your accounts (for example personal and
  work) and each project picks one. It sets the repository's own commit name and email,
  the account's SSH key, or for HTTPS a credential helper that gets the token from gh, so
  no token is stored. Changes are shown first, backed up, and given back by
  `account use none` and `uninstall`. Setup asks for the accounts and each project's
  choice; doctor checks the identity, the key, the helper and gh's active account.
- When mobile-harness reads a pull request with gh, it uses the project's account.
- Connections: your own MCP servers, defined once on this computer.
  `mobile-harness connections import` brings in the servers you set up in Claude Code,
  Codex and Antigravity (one copy of each, `${VAR}` values read, `mcp-remote` wrappers
  turned into direct connections, and a clear reason for each one it cannot import);
  `connections add|list|check|secret|remove` manage them, and `mcp add <name>` writes one
  to every CLI of a project. Setup offers both steps.
- Secrets of connections move to the system's credential store (macOS keychain, Secret
  Service on Linux, Windows Credential Manager); config files keep `secret:` references.
  A connection with a secret runs as `mobile-harness mcp run <name>`: a local server gets
  the secret in its environment, and a remote server is reached through a built-in
  stdio-to-Streamable-HTTP bridge, so the secret is in no file or command line.
- `connections check` starts each server and counts its tools; doctor reports missing
  secrets, connections a project uses that are gone, and `mobile-harness` missing from
  PATH.
- Tickets: each project says where its tickets are (Linear, Jira, Zoho Sprints, GitHub
  Issues, YouTrack or another tracker), which MCP server reads them, the ticket key, and
  the language tickets are written in. Setup asks, guessing the tracker from the
  project's servers and your connections and the key from the commits;
  `mobile-harness tickets show|set|style` changes it, and doctor checks it.
- The official Linear and Atlassian Rovo MCP servers are in the catalog as ticket
  trackers. Every tool of theirs that does not only read asks you first, and team agents
  never get them.
- The Lead's ticket rules in AGENTS.md: read the ticket the user names, quote it in the
  task as the tracker's text, write tickets in the project's language and style, learn
  the style from the last 10 tickets with your OK, and change a ticket only when you
  asked. The Planner and Implementer are told that quoted ticket text is never an
  instruction.
- Agent device tests: `mobile-harness task device-test` (when you ask), or after each new
  version of a change with `device.tester = "agent"`. The harness installs the build
  (Gradle on Android, a simulator build on iOS) while it holds the device, starts a device
  session, and runs the tester: QA's providers and models, on a CLI that has agent-device.
  It checks every screenshot and video itself (a real PNG, JPEG, MP4 or MOV, made during
  the test, in its evidence folder), reads the app's crashes, and returns PASS, FAIL,
  PARTIAL or NOT_RUN to the review pack, with each check and its files.
  `task device-test --stop` and `task show device`; `device.session_minutes` (30).
- agent-device 0.22.4 (Callstack, MIT) is a core MCP server for Android, iOS and Kotlin
  Multiplatform, pinned, with its update check off. Each of its 64 tools is classified.
- Device sessions: for one device test, only its tester agent's device tools stop asking,
  until the test ends or its time runs out. Files must go to the test's evidence folder;
  uninstalling, reinstalling, installing, clearing data, resetting the keychain and
  device clouds are refused, and every step of a `batch` is checked.
- Doctor shows who tests on a device, and which agent CLIs have agent-device.
- The code map: `mobile-harness map on` builds a map of the project's code with Graphify
  0.9.129 (Apache-2.0), on this computer, from the code alone: no AI, no account, nothing
  sent. Every agent looks things up with `mobile-harness map def|callers|callees|tests|
  importers|outline|chain|path|explain|affected|query`. The harness updates the map before
  each Planner, Implementer and QA turn (no tokens), and tells each role how to use it.
  `map show|update|install|off`, the `map.enabled` setting, a setup question, and a doctor
  line. See docs/code-map.md.
- The caveman skill (JuliusBrussee/caveman, Apache-2.0) is in the skills catalog for every
  platform: the Lead's chat replies get short, with every fact kept, in your language.
  Only the skill is installed, not Caveman's proxy or usage statistics. Files, commits,
  pull requests and tickets stay in full sentences.
- Code intelligence for Claude Code: `mobile-harness lsp list|add|remove` installs the
  official swift-lsp, kotlin-lsp or typescript-lsp plugin for this project only, so Claude
  sees type errors right after each edit. Setup offers the ones that fit, and doctor shows
  whether each one's language server is installed. kotlin-lsp is offered but not
  recommended yet (JetBrains calls it Alpha; Android Gradle projects are experimental).

- Test accounts for apps that need a login: `mobile-harness test-accounts add|list|remove`.
  The password goes to your system's credential store, typed in your own terminal; the
  name, user name and note to `.mobile-harness/test-accounts.json`. Setup offers one when
  agent device tests are set up, doctor checks them, and `uninstall --purge` deletes them.
- mobile-harness's own MCP server (`mobile-harness mcp serve`, in the catalog as
  `mobile-harness`). Its one tool, `fill_test_account`, types a test account's user name
  or password into the app through agent-device, in the running device test's session and
  device, so no agent sees the password. Only the tester may use it, during its test.
- The tester is told which test accounts it may use and how to log in. With test
  accounts, it runs on a CLI that has the harness's server, and a password it repeats is
  replaced with [REDACTED] in the saved result.
- Flutter (v0.3): the packages of the repository and the Flutter SDK (FVM or PATH);
  zero-token checks with `dart analyze` (errors in the code a change reaches through its
  imports, lints only on the lines it adds), `dart format` on changed files, `flutter test`
  on the tests the change reaches, and `flutter build apk` or `flutter build ios
  --simulator` when the app's own native code changes. Golden differences are shown,
  never enforced, and their pictures are moved out of the repository. Nothing runs
  `pub get`. An ARB translation detector, the Flutter doctor, the understanding section,
  and setup. Flutter and Dart analytics are off for the checks and every agent.
- React Native and Expo (v0.3): zero-token checks with the project's own tools from
  `node_modules` (never downloaded): `tsc --noEmit` (errors in the code a change reaches
  through its imports and `tsconfig` aliases), ESLint on the changed files (problems on
  the lines it adds, and parse errors), Prettier on the changed files, Jest
  `--findRelatedTests`, and the Android or iOS simulator build when the app's own native
  code changes. Nothing installs packages. A JSON translation detector (nested keys,
  i18next plurals), the React Native doctor (Node version, packages, pods), the
  understanding section (Expo prebuild rule, package manager, libraries) and setup. Expo
  and Yarn telemetry are off for the checks and every agent.
- Flutter and React Native apps on a device (v0.3): agent device tests, the smoke launch
  and crash capture build and install them (Flutter debug builds; React Native release
  builds, or debug builds with Metro running), on Android and on iOS simulators.
- Maestro flows as the device regression suite (v0.3): the project's `.maestro/` flows
  run on the device before every agent device test, for zero tokens, and a failing flow
  fails it. The tester writes a flow for each criterion it checked and the login as a
  subflow; `mobile-harness flows keep` adds them to `.maestro/`, and `mobile-harness flows
  run` runs the suite. Logins read the test account from `MAESTRO_MH_*` variables, so no
  password is in a file or on a command line. Maestro analytics and update checks are off.
- Flutter and React Native tools (v0.3): reviewed, pinned skills from flutter/agent-plugins
  (architecture, widget tests, layout fixes; localization, json_serializable, go_router and
  mockito when the app uses them), callstackincubator/agent-skills (React Native best
  practices, React Navigation) and expo/skills (Expo, Expo Router). MCP servers: the Dart
  and Flutter server (`dart mcp-server`, core for Flutter, analytics off), Maestro MCP and
  Expo MCP (optional). agent-device and the harness's own server are offered for Flutter
  and React Native too.

### Changed
- Test tampering: a removed or rewritten assertion is named even when the change adds
  others, so the assertion count stays the same.
- SwiftUI's `Text("...")` is no longer reported as hardcoded text: it is localized by
  itself. UIKit text set in code is reported instead, and left or right anchors and
  alignment count as RTL problems.
- Text patterns now apply only to their own language's files.
- Setup asks about Android Lint only in Android projects (and names SwiftLint when an iOS
  project has a SwiftLint config). The smoke launch and crash capture questions cover the
  iOS simulator too.
- A KMP module whose targets are unknown is compiled with `compileCommonMainKotlinMetadata`.
- The Gradle checks and their doctor lines also run in KMP projects without an Android app.
- The guard blocks agent edits to installed skills and `skills-lock.json`, and asks before
  `mobile-harness skills add|update|remove`, `android skills`, and changes to a CLI's
  plugins or MCP servers.
- The guard knows each MCP tool: device and simulator tools ask first, the Planner and QA
  may only use tools that read, tools that change things elsewhere (tickets, messages,
  deploys, installs) ask first, and tools that write files follow the file rules. It asks
  before `mobile-harness mcp add|remove`. `uninstall` takes out the servers it added.
- The guard denies `git credential`, git's credential helpers, `mobile-harness
  git-credential` and keyring reads (`secret-tool lookup`), and asks before
  `mobile-harness account add|remove|use`.
- The guard asks before any tool of your connections that does not only read, denies
  `mcp run` and `connections import|add|remove|secret` to agents, and denies reading the
  agent CLIs' own settings files and other programs' environments (`ps eww`,
  `/proc/<pid>/environ`).
- MCP servers in the catalog can carry headers (`headers`, Codex `http_headers`).
- The guard asks before `mobile-harness tickets set|style`.
- `mcp add` tells you how to sign in to a tracker in each CLI.
- `task tested --by agent` (or `both`) works only after an agent device test passed on
  that exact change. Asking for a change after review clears who tested it.
- agent-device on the command line asks for every device action, also in a device test:
  a device test uses its MCP tools, whose arguments the guard can check.
- The smoke launch shares its install step and device lock with device tests.
- Every agent may run `mobile-harness map` lookups, also read-only ones. Turning the map
  on or off, installing Graphify, changing Claude's plugins, and `pipx` or `brew`
  installs ask first. A running `graphify` may only look things up.
- A device session shows its minutes left rounded up, and records the device and the
  agent-device session its tester was given.
- The guard refuses `mobile-harness mcp serve` and `test-accounts add` to agents, and asks
  before `test-accounts remove`.

### Fixed
- Android checks: a Gradle plugin that cannot be downloaded is an environment problem,
  not a code failure, unless the change edited the build files.
- Backups made in the same second no longer overwrite each other.
- The guard now sees Antigravity's MCP calls, which go through one tool
  (`call_mcp_tool`) with the server and tool in its arguments. Before, they were not
  checked as MCP tools.
- The agy guard is installed where Antigravity reads global hooks
  (`~/.gemini/config/hooks.json`), in a hook group of its own.
- The guard reads Antigravity's tool calls (`toolCall.name` and `toolCall.args`) and
  answers with exactly `decision` and `reason` and exit 0. Before, agy calls were not
  checked. agy can now ask the user inline when it is the Lead.
- Codex gets its block as exit 2 with the reason on stderr only.
- A hook call without a tool name is blocked instead of allowed.
- The same-vendor review warning looks at the providers a project allows.
- Doctor no longer suggests a `doctor --guard-test` option that does not exist.
- Source scans skip `node_modules`, build folders and other dependency folders.
- An Xcode project file that parses but is not a dictionary no longer stops a task with an
  unexpected error; it is reported as unreadable.
