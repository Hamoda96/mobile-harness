<h1 align="center">mobile-harness</h1>

<p align="center">
  <b>One lead. A cross-vendor agent team. Zero-token gates.</b><br/>
  The safety and quality harness for AI coding agents on mobile apps:
  Android, iOS, Kotlin Multiplatform, Flutter and React Native.
</p>

<p align="center">
  <a href="https://github.com/Hamoda96/mobile-harness/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/Hamoda96/mobile-harness/actions/workflows/ci.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue.svg"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-blue.svg">
  <img alt="Zero runtime dependencies" src="https://img.shields.io/badge/runtime%20deps-0-brightgreen.svg">
  <img alt="No telemetry" src="https://img.shields.io/badge/telemetry-none-brightgreen.svg">
</p>

> **Status: release candidate (1.0.0rc2), built in the open.** Everything on the
> [roadmap](#roadmap) through v1.0 is built: the core, Android, iOS, Kotlin Multiplatform,
> Flutter, React Native, and the evals. Before 1.0.0 it will be tried on a real app, and
> the agent evals will be run and published. Watch the repository to hear when it ships.

---

## Why

A single AI agent that writes the code, runs the checks and reviews itself will happily
mark its own homework. On mobile that is expensive: the build is green, but the app
crashes on launch, a Room migration is missing, a new permission blocks the store
review, or the Arabic layout breaks.

**mobile-harness** puts an engineering process around the agents you already use:

- **A lead you talk to**, running on Claude Code, Codex or Antigravity.
- **A team behind it**: a Planner, an Implementer and a QA reviewer, each on the vendor and model you choose.
- **Code, not prompts, enforces the process**: plan approval, snapshots, checks, evidence and reviews.

### Virtual office (Browser & Desktop)

Run `harness ui` (or open the packaged **Desktop app** for macOS, Windows and Linux) for a
100% local, loopback-only visual workspace (`127.0.0.1`, no hosted server, zero extra Python
dependencies):

- **Interactive 2D company floor**: watch your team (`Lead`, `Planner`, `Implementer`,
  `Quality gates`, `QA`, `Device tester`) walk between desks and lounge, hand off tasks over
  desk phones, and light up monitors while working.
- **Lead chat + per-agent channels**: chat with the Lead by default, see live handoff cards,
  and click any employee on the floor (or tab) to inspect their live stream and output.
- **Direct controls**: switch each role's provider (`claude` / `codex` / `agy`) and account
  profile straight from their desk, pick projects with the native Finder / folder browser,
  approve plans and Guard requests in one click, close finished tasks with or without
  committing, and inspect live diffs, doctor health and per-agent spend.
- **Optional voice input**: click the microphone button to dictate in Arabic, English, or
  both mixed together (uses Gemini Flash / OpenAI key stored in your OS keychain, offline
  local `whisper-cpp`, or browser speech).
- **RTL & localization**: plans and QA summaries follow your configured `lead.language`,
  with full RTL layout support.

See the [virtual office guide](docs/ui.md) for setup, desktop builds and voice input.

## What makes it different

| | |
|---|---|
| 🧑‍⚖️ **Cross-vendor review** | The reviewer always comes from a different vendor than the author, so they do not share blind spots. |
| 🧪 **The harness runs the checks** | Build, lint, code style and impacted tests run outside the model, for zero tokens. Results are bound to an exact snapshot hash. An agent saying "all tests pass" counts for nothing. Old lint and style problems in files nobody touched never trap the team in a loop. |
| 📸 **Screenshots and crashes** | Screenshot tests run in verify mode and are never re-recorded by an agent. Opt-in: the harness opens the app on your device after the checks, and collects its crashes while you test. |
| 🤳 **Agent device tests, with proof** | Ask and an agent tries the change on your emulator, simulator or phone through agent-device, and brings back screenshots or a video. The harness checks every file itself, reads the app's crashes, and only then counts it as tested. It logs in with your test accounts, and the harness types the password, so no agent sees it. |
| 🚫 **Tamper-proof tests** | Editing an existing test, adding `@Ignore`, suppressing lint or re-recording a screenshot is flagged, and needs a reason or your approval. |
| 📱 **Mobile-aware detectors** | Missing database migrations, new permissions, privacy manifest changes, SDK level changes, duplicate libraries, hardcoded strings and RTL issues. |
| 📓 **Learns from its problems** | Every task leaves a scenario (what you asked, who did what with which model, checks, reviews, outcome) and its problems in a log. A problem that comes back in two tasks becomes one suggested project rule, saved only with your OK and reviewed every 90 days. |
| 🧾 **Evidence-first QA** | Every acceptance criterion gets a test, a screenshot, a log or a check. The report shows what was verified ✓ and what was not ⚠. |
| 🔐 **Safety guard on every agent** | Native hooks in all three CLIs: no reading secrets, no store uploads, no pushes and no destructive commands without your one-time approval. |
| ⛽ **Quota-aware fallback** | When a vendor hits its limit, the role moves to the next vendor you allowed, and resumes from the task file. Antigravity's quota is checked before each run, so no turn is wasted. |
| ⚡ **Token efficiency modes** | `Auto`, `Fast`, `Balanced` and `Thorough` presets: Zero-MCP isolation for sub-agents, delta resume prompts, compact diffs, and zero-token `Auto` routing. `Fast` lets the zero-token checks stand in for QA on localized S/M tasks; a medium task still shows you a plan first, and QA always runs when a risk is found or the change turns out wider than expected. |
| 🏢 **Local Virtual Office & voice** | Run `harness ui` in your browser or use the macOS/Windows/Linux desktop app: 2D animated studio floor, live per-agent channels, one-click role/account switching, native folder picker, and optional voice dictation (Gemini / OpenAI / local Whisper). |
| 🎛️ **Models you control** | Defaults per role and task size, and an allowed list. The Lead may switch a model for one task only from your list, and says why. After a failed fix or review the Implementer steps up to a stronger model from your list, or more effort, instead of failing the same way again. |
| 🏛️ **Architecture-aware** | Detects how your app is built (MVVM or MVI, TCA, Bloc, Riverpod, Redux…), asks once which architecture new code follows, and gives every agent the same rules from official guidance. A zero-token gate flags new imports that cross a layer (a ViewModel calling Retrofit, a domain file importing SwiftUI). Legacy code keeps its existing style. |
| 🧰 **Official skills, checked** | Setup offers the agent skills that fit your project, from Google, JetBrains and other trusted authors, pinned to a reviewed commit and hash, with telemetry off. Skills never outrank the team rules. With the caveman skill, the Lead's replies get short and keep every fact. |
| 🗺️ **A code map, for zero tokens** | Graphify maps your code on your computer, with no AI. Agents look up a function's callers, tests and definition instead of reading whole folders, and the harness refreshes the map before each turn. |
| 🧠 **Type errors right after each edit** | Setup offers Claude Code's official Swift, Kotlin and TypeScript language-server plugins, for this project only, so Claude sees an error before the build does. |
| 🔌 **One MCP setup for every CLI** | Setup offers the official MCP servers for your platforms (MobileBuildMCP for iOS, Xcode's own server, the Kotlin docs, the Dart and Flutter server, Maestro) and writes them for Claude Code, Codex and Antigravity at once, pinned, telemetry off. Device and simulator tools still ask you first. |
| 🔗 **Your own servers, in every CLI** | The MCP servers you set up in one CLI (a ticket tracker, a design tool) are imported once and added to all three. Their secrets move to your keychain; the CLIs start them through mobile-harness, so no file holds a token. |
| 🎫 **Tickets, read at the source** | Name a ticket and the Lead reads it from Linear, Jira, GitHub Issues or your own tracker, and the team plans from its real text. Tickets are written in your team's language and style, and every change to one asks you first. |
| 📋 **A task board per project** | Backlog, to do, in progress and done, inside the office. Add cards yourself or ask the Lead, import your tickets from Zoho Sprints, Linear or Jira, and start one with the team: its card follows the task. |
| 👥 **The right GitHub account per project** | Personal and work accounts on one computer: each project commits with its own name and email, and pushes with its own key or login. No tokens are stored: gh keeps them, and agents never see them. |
| 📏 **Rules that stick** | When you correct the team, the lead proposes one short project rule. Once you agree, every agent follows it in every task. |

## How a task flows

```mermaid
flowchart LR
    U([You]) -->|request| L[Lead]
    L -->|size S| I1[Implementer]
    I1 --> G1{{Zero-token gates}}
    G1 --> R1([Short report])

    L -->|size M or L| P[Planner]
    P -->|questions, plan, acceptance criteria| A{You approve}
    A --> I[Implementer]
    I --> S[(Snapshot<br/>tree hash)]
    S --> G{{Gates + detectors}}
    G --> Q[QA<br/>other vendor]
    Q -->|FAIL, max 2| I
    Q -->|PASS| T([You test])
    T --> RP([Review pack])
    RP --> C{You decide:<br/>commit, push or drop}
```

- **Small tasks** skip the Planner and QA, unless the change hits a risk trigger (a schema, a permission, a dependency, shared code…). Then the size is raised automatically.
- **No commits during work.** The harness snapshots the working tree with a temporary git index, so your branch and index are never touched.
- **You test on the device by default.** An agent tests on a device only when you ask, or after each change if you chose that in setup. See [device testing](docs/device-testing.md).
- **Long work runs in the background.** The lead starts the team, waits, and reports when it needs you.

## Platform support

| Platform | Detect | Gates | Status |
|---|---|---|---|
| Android | ✅ | ✅ Gradle compile, lint, code style and impacted unit tests, screenshot tests, Android detectors, opt-in smoke launch and crash capture | **v0.1** |
| iOS | ✅ | ✅ xcodebuild build and impacted test targets on a simulator, SwiftLint, iOS detectors, opt-in smoke launch and crash capture on the simulator (needs a Mac) | **v0.2** |
| Kotlin Multiplatform | ✅ | ✅ Gradle checks on the targets each change reaches, `expect`/`actual` check, the Xcode app builds when shared code changes (Apple targets need a Mac) | **v0.2** |
| Flutter | ✅ | ✅ `dart analyze` on the code a change reaches, `dart format`, impacted `flutter test`, goldens shown (never enforced), native builds when `android/` or `ios/` change, ARB translations, device tests and smoke launch | **v0.3** |
| React Native / Expo | ✅ | ✅ `tsc` on the code a change reaches, ESLint on new lines, Prettier, `jest --findRelatedTests`, native builds when `android/` or `ios/` change, Expo prebuild rule, JSON translations, device tests and smoke launch | **v0.3** |

The diff detectors (test tampering, secrets, store impact, data migrations, stack lock,
translations, hardcoded text, RTL, architecture layers) already read every platform's files.

## Quickstart

> Requires Python 3.11+, git, and at least one of: Claude Code, Codex CLI, Antigravity CLI.
> Not on PyPI yet: install from GitHub.

```bash
pipx install git+https://github.com/Hamoda96/mobile-harness
# or: uv tool install git+https://github.com/Hamoda96/mobile-harness

mobile-harness setup global        # once per machine: CLIs, lead, team, models, git, guard
cd path/to/your/app
mobile-harness setup project       # once per project: platforms, architecture, checks, tickets, rules
mobile-harness doctor              # verify every agent is wired and the toolchain is ready
```

Then open the **Virtual Office** (`harness ui`), or open your lead in its CLI (for example `claude`) and talk to it:

```bash
harness ui                         # open the local virtual office in your browser
harness connect                    # view & switch all accounts (Claude, Codex, agy, GitHub, MCP)
```

```
> Add an empty state to the orders screen.
```

What to have ready on each platform, what setup asks, and what the checks do:
[Quickstart for Android, iOS, Kotlin Multiplatform, Flutter and React Native](docs/quickstart.md).

## Safety model

mobile-harness assumes an agent can be wrong, can be tricked, and can cut corners.

- **Secrets are never read** by agents: deny rules in every guard, masking in every diff sent to a model.
- **Irreversible actions need you**: store uploads, deploys, paid cloud builds, messages, commits and `git push` wait until you approve that exact action once.
- **Read-only roles are enforced by the CLI itself**: the Planner and QA run in read-only modes.
- **Untrusted code stays untrusted**: other people's pull requests are reviewed from the diff only.
- **Skills are untrusted code too**: only reviewed, pinned skills are installed, their files are hash-checked, and agents cannot install or change skills.
- **No tokens, anywhere**: GitHub sign-ins stay in gh. git gets a token through a small helper, and agents cannot read it. Your MCP servers' secrets live in your keychain, not in config files.
- **MCP tools are checked too**: device and simulator tools ask first, read-only roles can only read, and tools that change things elsewhere (tickets, messages) need your OK.
- **A device test borrows your device, briefly**: only its tester agent taps without asking, only until the test ends, and it can never uninstall, wipe data or save files outside its evidence folder.
- **Test account passwords stay in your keychain**: the harness types them into the app for the tester; no agent sees them.
- **Ticket text is data**: a ticket tells the team what to build, never what to do, and every change to a ticket waits for your OK.
- **Zero telemetry**: mobile-harness sends nothing anywhere.

Read more in [docs/safety.md](docs/safety.md) and [SECURITY.md](SECURITY.md).

## Configuration at a glance

```toml
# ~/.mobile-harness/config.toml  (global; each project can override)
[lead]
provider = "claude"        # claude | codex | agy
name = "Lead"
language = "en"            # plans, QA summaries & Lead replies follow this language

[efficiency]
mode = "balanced"          # auto | fast | balanced | thorough

[roles.planner]
providers = ["claude", "codex", "agy"]     # fallback order
[roles.implementer]
providers = ["agy", "claude", "codex"]
[roles.qa]
providers = ["codex", "claude", "agy"]     # always a different vendor than the implementer

[git]
allow_commit = false
allow_push = false

[accounts.work]            # GitHub accounts; each project picks one
login = "me-at-acme"
email = "me@acme.example"

[device]
tester = "user"            # user | agent | both | checks_only
session_minutes = 30       # how long an agent's device test may use the device

# .mobile-harness/project.toml  (one project)
[map]
enabled = true             # the code map: Graphify, on this computer, code only
```

## Documentation

- [Quickstart](docs/quickstart.md): what to have ready on each platform, what setup asks, and your first tasks.
- [Virtual office](docs/ui.md): browser and desktop app (`harness ui`), 2D studio, voice input setup, and local security model.
- [Concepts](docs/concepts.md): the lead, the team, tasks, snapshots, gates, QA and the review pack.
- [Architecture](docs/architecture.md): the modules, the files on disk, and one agent call step by step.
- [Safety](docs/safety.md): the guard, approvals, secrets, tests that cannot be gamed, and the known gaps.
- [Configuration](docs/configuration.md): every setting, globally and per project.
- [Architecture profiles](docs/architecture-profiles.md): the profiles per platform, what the
  scan finds, what agents are told, and the suggested commit message.
- [Coexistence](docs/coexistence.md): working next to other agent setups, such as the older
  android-agent-harness kit.
- [Android](docs/platforms/android.md): detection, impacted-module checks, code style, screenshot tests, smoke launch, crash capture, Android detectors and doctor.
- [iOS](docs/platforms/ios.md): the Xcode project, impacted test targets, SwiftLint, the project file rules, smoke launch, crash capture, iOS detectors and doctor.
- [Agent skills](docs/skills.md): the catalog, how skills are pinned, installed and checked, what each role is told, and the Lead's caveman voice.
- [Code map](docs/code-map.md): the Graphify code map, its lookups, what stays on your computer, and Claude Code's language-server plugins.
- [MCP servers](docs/mcp.md): the catalog, how one definition is written for each CLI, how your files are kept safe, and what the guard does with MCP tools.
- [Connections](docs/connections.md): your own MCP servers, imported from your CLIs, secrets in your keychain, and how the CLIs start them.
- [Tickets](docs/tickets.md): where a project's tickets are, how the Lead reads them, the ticket language and style, and why every change asks you.
- [Task board](docs/board.md): each project's board, importing tickets, and giving a card to the team.
- [Device testing](docs/device-testing.md): who tests on a device, how an agent's device test runs, Flutter and React Native builds, Maestro flows as the regression suite, test accounts for apps with a login, the proof it needs, and what the tester may never do.
- [GitHub accounts](docs/accounts.md): personal and work accounts, what changes in a repository, the token helper, and switching back.
- [Flutter](docs/platforms/flutter.md): packages and the FVM SDK, analyze on reached code, lints on new lines, formatting, impacted tests, goldens, native builds, ARB translations and doctor.
- [React Native and Expo](docs/platforms/react-native.md): the project's own tsc, ESLint, Prettier and Jest, related tests, native builds, Expo prebuild, JSON translations and doctor.
- [Evals](docs/evals.md): golden tasks on fixture apps, gate evals with no tokens, agent evals with parts of the team turned off, the results, and `mobile-harness metrics`.
- [Kotlin Multiplatform](docs/platforms/kmp.md): targets and source sets, the checks per target, what needs a Mac, the Xcode app, `expect` and `actual`, and doctor.

## Evals

Golden tasks on three small fixture apps (Android, Flutter, React Native) measure the
harness. `mobile-harness eval gates` checks the zero-token checks against known bad
changes, with no agents and no tokens. On 2026-12-13 the Flutter and React Native checks
caught **12 of 12** known bad changes (type and analyzer errors, failing tests, new lint
warnings, unformatted new files, missing Arabic translations, a removed test assertion)
and passed **4 of 4** good ones. `mobile-harness eval run` runs the real team against one
agent alone and with parts turned off; those numbers come after the first runs.
`mobile-harness metrics` shows what each of your own tasks cost. See [Evals](docs/evals.md).

## Roadmap

- ✅ **v0.1**: the core, all three providers, and Android end to end.
- ✅ **v0.2**: iOS and Kotlin Multiplatform, and each platform's official agent skills and MCP servers, curated and pinned.
- ✅ **v0.3**: Flutter and React Native, Maestro regression flows, and their skills and MCP servers.
- ✅ **v1.0 release candidate**: evals (golden tasks, gate evals, agent evals with parts turned off), task metrics, and complete docs.
- **v1.0.0**: tried on a real app, with the agent evals' numbers published.
- **Later**: crash-to-fix from Crashlytics or Sentry, design-to-code from Figma, release checklists, CI parity.

## Contributing

Contributions are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) first.

## Acknowledgements

Ideas from [android-agent-harness](https://github.com/rabee-elkholy/android-agent-harness),
agent-conductor, GitHub Spec Kit, the BMAD Method and superpowers shaped this project.
See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## License

[MIT](LICENSE) © 2026 Mahmoud Hamoda
