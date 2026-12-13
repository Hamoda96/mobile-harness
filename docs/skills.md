# Agent skills

Agent skills are folders of instructions (a `SKILL.md` and its references) that teach a
coding agent one job, such as writing Swift Testing tests or upgrading to Android Gradle
Plugin 9. Claude Code, Codex and Antigravity all read them, and load a skill only when a
task needs it.

A skill runs with the agent's full permissions, so mobile-harness treats skills as
untrusted code. It installs only skills from a short catalog: official or well-known
sources, each pinned to a commit the maintainers read, and to the hash of its files.

## What fits your project

`mobile-harness setup project` lists the skills that fit, and installs them when you say
yes. `mobile-harness skills` shows them at any time:

```text
Installed:
  ✓ swift-concurrency-pro: the reviewed version (Paul Hudson)
Recommended for this project, not installed:
  - swiftui-pro (Paul Hudson, MIT): modern, fast and maintainable SwiftUI
Optional (install by name when you need one):
  - swiftdata-pro (Paul Hudson, MIT): SwiftData models, queries and migrations
```

A skill is recommended when it is a core skill of one of your platforms, or when the
project uses what it is about (Compose, SwiftData, an Android Gradle Plugin older than 9...).
Optional skills are for one kind of task, or carry scripts; install them by name when you
need them.

## The catalog

| Skill | Source | When it is recommended |
|---|---|---|
| `caveman` | [JuliusBrussee/caveman](https://github.com/JuliusBrussee/caveman) (Julius Brussee, Apache-2.0) | every project (the Lead's voice, see below) |
| `testing-setup` | [android/skills](https://github.com/android/skills) (Google, Apache-2.0) | every Android project |
| `jetpack-compose-performance` | android/skills | the app uses Compose |
| `migrate-xml-views-to-jetpack-compose` | android/skills | the app has XML layouts and Compose |
| `navigation-3` | android/skills | the app uses Navigation 3 |
| `agp-9-upgrade` | android/skills | Android Gradle Plugin is older than 9 |
| `edge-to-edge`, `adaptive`, `anr-audit-and-fix` | android/skills | optional |
| `r8-analyzer`, `play-policy-insights` | android/skills | optional (they have scripts) |
| `android-permissions-security`, `android-intent-security` | android/skills | optional (reviews) |
| `android-cli` | android/skills | optional (needs Google's Android CLI) |
| `swift-concurrency-pro` | [twostraws](https://github.com/twostraws/Swift-Concurrency-Agent-Skill) (Paul Hudson, MIT) | every iOS project |
| `swiftui-pro` | [twostraws](https://github.com/twostraws/SwiftUI-Agent-Skill) | the app uses SwiftUI |
| `swift-testing-pro` | [twostraws](https://github.com/twostraws/Swift-Testing-Agent-Skill) | the tests use Swift Testing |
| `swiftdata-pro` | [twostraws](https://github.com/twostraws/SwiftData-Agent-Skill) | the app uses SwiftData |
| `kotlin-tooling-agp9-migration` | [Kotlin/kotlin-agent-skills](https://github.com/Kotlin/kotlin-agent-skills) (JetBrains, Apache-2.0) | a KMP project on Android Gradle Plugin older than 9 |
| `kotlin-tooling-native-build-performance`, `kotlin-tooling-cocoapods-spm-migration`, `kotlin-native-swift-export-migration`, `kotlin-tooling-java-to-kotlin` | Kotlin/kotlin-agent-skills | optional |
| `flutter-apply-architecture-best-practices`, `flutter-add-widget-test`, `flutter-fix-layout-issues` | [flutter/agent-plugins](https://github.com/flutter/agent-plugins) (the Flutter team, BSD-3-Clause) | every Flutter project |
| `flutter-setup-localization` | flutter/agent-plugins | the app has ARB translations or gen-l10n |
| `flutter-implement-json-serialization` | flutter/agent-plugins | the app uses json_serializable |
| `flutter-setup-declarative-routing` | flutter/agent-plugins | the app uses go_router |
| `dart-generate-test-mocks` | flutter/agent-plugins | the tests use mockito |
| `flutter-add-integration-test`, `dart-resolve-package-conflicts` | flutter/agent-plugins | optional |
| `react-native-best-practices` | [callstackincubator/agent-skills](https://github.com/callstackincubator/agent-skills) (Callstack, MIT) | every React Native project |
| `react-navigation` | callstackincubator/agent-skills | the app uses React Navigation |
| `upgrading-react-native` | callstackincubator/agent-skills | optional |
| `expo-overview` | [expo/skills](https://github.com/expo/skills) (Expo, MIT) | the app uses Expo |
| `expo-router` | expo/skills | the app uses Expo Router |
| `expo-upgrade` | expo/skills | optional |

`mobile-harness skills` notes what to know about a skill before you add it, for example
"some steps edit project.pbxproj; the guard blocks them, so you do those steps in Xcode".

## Commands

```bash
mobile-harness skills                       # what is installed, recommended and optional
mobile-harness skills add --recommended     # the skills that fit this project
mobile-harness skills add swiftdata-pro     # one skill by name
mobile-harness skills update                # move to a newer reviewed version
mobile-harness skills remove swiftdata-pro
mobile-harness skills check                 # are the installed files still the reviewed ones?
```

`add`, `update` and `remove` show what will change and ask first (`--yes` skips the
question). They wait until no task is open, so a task's changes stay apart. When the
Lead runs them for you, the guard asks for your approval first.

## How a skill is installed and checked

1. mobile-harness runs the open skills installer, pinned to one version:
   `npx -y skills@1.10.1 add <repo>@<reviewed commit> --skill <name> -a claude-code -a codex -a antigravity-cli -y --no-gitignore`,
   only for the CLIs the project allows. Its telemetry is off (`DISABLE_TELEMETRY=1`,
   `DO_NOT_TRACK=1`), which also turns off its online audit; the steps below stand in for it.
2. The files written must hash to the value the maintainers reviewed (the same
   `computedHash` the installer keeps in `skills-lock.json`). Anything else is removed
   again, and you are told why.
3. A local review reads every file. Hidden characters (zero-width spaces, direction
   overrides, Unicode tags) and instructions to deceive you block the skill. Scripts, and
   steps the team rules do not allow (commits, `curl | sh`, installs, editing
   `project.pbxproj`), are listed for you.

`mobile-harness skills check` and `mobile-harness doctor` repeat the hash check offline,
without Node: a skill whose files changed after it was installed is reported.

## Where the files go

- `.agents/skills/<name>/`: the skill, read by Codex and Antigravity.
- `.claude/skills/<name>`: a link to it, read by Claude Code.
- `skills-lock.json`: what was installed, from which commit, with its hash.

They stay on your computer: mobile-harness hides them from git in `.git/info/exclude`.
If your team already tracks `skills-lock.json` in git, installs change it like any other
file, and you decide whether to commit it.

Agents cannot install, change or remove skills: the guard blocks edits to these files,
and asks you before `npx skills`, `android skills`, or any change to a CLI's plugins or
MCP servers.

## What each role is told

The Planner, the Implementer and QA each get a short list of the installed skills that
help their work, for example QA gets `swift-testing-pro`. Every role, and the Lead in
AGENTS.md, is told that skills give know-how, not permission: when a skill says to
commit, push, install software, run its scripts, delete files or edit `project.pbxproj`,
the team rules and the guard win.

## The Lead's voice (caveman)

With `caveman` installed, the Lead's instructions in AGENTS.md tell it to talk to you in
the caveman voice: the answer first, short sentences, and every fact, number, path and
command kept, in the reply language you chose. Files, commits, pull requests and tickets
stay in full sentences, and so does the team's work: the Planner, the Implementer and QA
are not told to use it.

- Only the skill is installed: one `SKILL.md` and a README, plain text, no scripts.
  Caveman's own installer also adds a proxy, usage statistics and cloud routing;
  mobile-harness installs none of them.
- Say "normal mode" to the Lead to turn it off for a chat, or `mobile-harness skills
  remove caveman` to turn it off for the project.
- Expect a small saving. In the author's tests the voice wrote 3% fewer output tokens than
  a plain "Answer concisely." (JetBrains measured 8.5% fewer on 86 coding tasks, with no
  measurable loss in quality), and its rules cost about 1,160 tokens of input when they are
  loaded. The main gain is replies that are faster to read.

## Requirements and limits

- Installing needs Node.js 22.20 or newer and access to GitHub. Checking needs neither.
- Only catalog skills are installed by mobile-harness. Skills you add yourself (with
  `npx skills` or Android CLI) are listed as yours and checked for hidden text, but not
  against a review.
- A new reviewed version comes with a new mobile-harness release; `skills update` shows a
  link to the changes and asks before installing it.
