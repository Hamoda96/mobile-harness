# Quickstart

The same five steps on every platform. The platform sections below say what to have ready
before step 3, and what you get.

```bash
# 1. Install (Python 3.11+, git). Not on PyPI yet:
pipx install git+https://github.com/Hamoda96/mobile-harness

# 2. Once per computer: your CLIs, the Lead, the team, models, GitHub accounts, the guard
mobile-harness setup global

# 3. Once per app, from the app's folder
cd path/to/your/app
mobile-harness setup project

# 4. Check that everything is wired
mobile-harness doctor

# 5. Talk to your Lead in its CLI (claude, codex or agy)
claude
> Add an empty state to the orders screen.
```

Setup asks every question once, with a default you can take by pressing Enter. You can
change any answer later with `mobile-harness config` or by asking the Lead.

On every platform, project setup asks which architecture new code follows (or says the
one it found, when the code is clean), the backend agents may use (never production),
which vendors may see the code, the GitHub account, and whether to add the code map, the
agent skills and MCP servers that fit, test accounts, where the tickets are, and the
Lead's instructions in `AGENTS.md` and `CLAUDE.md`. Who tests on a device (you, an agent,
or both) is a global question.

You need at least one of Claude Code, Codex CLI and Antigravity CLI, signed in. With two or
three vendors, QA always comes from a different vendor than the code's author.

## Android

**Have ready:** the app builds with `./gradlew assembleDebug`; a JDK 17 or newer (Android
Studio's bundled JDK is fine); the Android SDK and `adb`.

**Setup also asks:** the build variant the checks use, whether Android Lint runs in the
checks, and whether to open the app on your device after the checks and read its crashes
while you test (both off by default).

**You get:** compile, lint, code style and unit tests only for the modules a change
reaches, screenshot tests in verify mode, EN/other-language string parity, and the
Android detectors (Room migrations, new permissions, SDK levels, duplicate libraries).
Opt-in: open the app on your device after the checks, and read its crashes while you test.
See [Android](platforms/android.md).

## iOS

**Have ready:** a Mac with Xcode selected (`xcode-select -p`); the app builds in Xcode; a
shared scheme is best. SwiftLint, XcodeGen or Tuist only if the project uses them.

**Setup also asks:** the scheme the checks build and test, when there are several. It picks
an iPhone simulator on the newest iOS (change it with `mobile-harness config set
ios.simulator`), and offers the smoke launch and crash capture on the simulator. The MCP
servers it offers include MobileBuildMCP; Xcode's own server is optional.

**You get:** an xcodebuild build and only the test targets a change reaches, on a
simulator; SwiftLint on changed files; the project-file rules (agents never hand-edit
`project.pbxproj`; new files must join their target). Off a Mac the iOS checks are
skipped and the report says so. See [iOS](platforms/ios.md).

## Kotlin Multiplatform

**Have ready:** what Android needs; for the Apple targets and the Xcode app, a Mac with
Xcode.

**Setup also asks:** the Android and iOS questions above.

**You get:** Gradle checks for the targets and source sets each change reaches, a check
that every `expect` has its `actual`, and the Xcode app built when shared code changes.
See [Kotlin Multiplatform](platforms/kmp.md).

## Flutter

**Have ready:** `flutter pub get` already run (the harness never fetches packages); the
Flutter SDK on your `PATH`, or the version FVM pins in `.fvmrc`.

**Setup also asks:** whether the Dart lints run (on the lines a change adds). It says which
Flutter SDK the checks use, and the architectures it offers are Bloc, Riverpod and MVVM
(Flutter's own guide). The skills come from flutter/agent-plugins, and the Dart MCP server
is part of the SDK.

**You get:** `dart analyze` on the code a change reaches, the lints on new lines only,
`dart format`, the tests related to the change, golden diffs shown (never enforced),
native builds when `android/` or `ios/` change, and ARB translation parity. Analytics are
turned off for every Flutter and Dart command. See [Flutter](platforms/flutter.md).

## React Native and Expo

**Have ready:** packages installed with the project's own package manager (`npm ci`,
`yarn`, `pnpm install` or `bun install`); the Node version the project asks for. Expo apps
that make their native folders with `expo prebuild` are fine.

**Setup also asks:** whether ESLint runs (on the lines a change adds). It says which of the
project's own tools the checks use. The skills come from Callstack and Expo. Device builds
are release builds by default; `react_native.device_build = "debug"` uses Metro instead.

**You get:** the project's own `tsc` on the code a change reaches, ESLint on new lines,
Prettier, `jest --findRelatedTests`, native builds when `android/` or `ios/` change, the
Expo rule (no hand edits in folders prebuild makes), and JSON translation parity.
See [React Native and Expo](platforms/react-native.md).

## Your first tasks

- **Small** ("fix the typo on the login screen"): one agent changes it, the checks run, and
  you get a short report.
- **Medium or large** ("add search to the orders list"): the Planner may ask questions,
  then shows a short plan with acceptance criteria. Approve it, and the Implementer, the
  checks and QA (another vendor) run in the background. You get a review pack with what was
  verified and what was not.
- **Test it** on your device (the default), or ask the Lead: "try it on the emulator and
  send screenshots". See [device testing](device-testing.md).
- **Decide**: close it, ask for a change, or roll it back. Commits and pushes happen only if
  you allowed them in setup and say so.

After a few tasks, `mobile-harness metrics` shows what each one cost and how often the work
came back. See [Evals](evals.md).
