# React Native and Expo

React Native is supported from v0.3, with the React Native CLI or Expo. The checks run
wherever Node runs (macOS, Linux, Windows); only the iOS build of the app's own iOS code
needs a Mac.

## What setup detects

`mobile-harness setup project` reads the project's files, without running Node:

- the app: a `package.json` at the repository root that depends on `react-native` or
  `expo`,
- the package manager, from the lock file (`package-lock.json`, `yarn.lock`,
  `pnpm-lock.yaml`, `bun.lock`),
- the tools the project has set up: TypeScript (`tsconfig.json`), ESLint (flat or
  legacy config), Prettier and Jest,
- Expo, and whether `android/` and `ios/` come from `expo prebuild` (Continuous Native
  Generation: the folders are missing or in `.gitignore`) or are part of the repository,
- translations: JSON files named by language (`locales/en.json`, `locales/ar.json`) or
  in a folder per language (`locales/en/common.json`),
- navigation and state libraries (Expo Router, React Navigation, Redux Toolkit, Zustand,
  MobX, Jotai, TanStack Query) and snapshot tests.

`mobile-harness scan` writes this to `.mobile-harness/understanding.md`, with the rules
agents follow: add a package with the project's package manager so the lock file is part
of the change (with Expo, prefer `npx expo install`), and in an Expo prebuild project
never create or edit `android/` or `ios/`: change `app.json` or `app.config` and config
plugins instead.

## The checks

After every Implementer turn, mobile-harness runs these itself, for zero tokens. Each
runs only when the project has set the tool up, with the copy installed in its
`node_modules`, started as `node <tool>`: nothing is downloaded, and no `npx` is needed.

| Check | Runs on | Fails the checks |
|---|---|---|
| `tsc --noEmit` | the whole project | a type error in code the change reaches |
| ESLint | the changed files | a problem on a line the change added; a file that no longer parses |
| Prettier | the changed files | a file the change left unformatted (see below) |
| Jest | `--findRelatedTests` on the changed files | a failing test, or a test file that cannot run |
| `gradlew app:assembleDebug` | when `android/` code changed | a Kotlin, Java or Gradle error |
| `xcodebuild` for the simulator | when `ios/` code changed, on a Mac | a Swift, Objective-C or Xcode error |

**Which code a change reaches.** mobile-harness reads the `import`, `export`,
`require()` and `jest.mock()` lines of every JavaScript and TypeScript file, with
relative paths and the `paths` aliases of `tsconfig.json` (`@/components/Button`). A
change reaches its own files and every file that uses them, directly or through others.
Platform files count as one: a change to `Button.ios.tsx` reaches the files that import
`./Button`.

**Errors that were there before.** A type error in a file the change cannot reach did
not come from this change. It is reported as a note, and does not fail the checks. When
`package.json`, the lock file, `tsconfig.json`, the Babel, Metro or Jest config, or
`app.json` changes, every type error counts and every test runs. So do all tests when
more than 30 files changed.

**Lint counts only on new lines.** ESLint runs on the changed files with the project's
own config. An error or warning on a line the change added fails the checks; old
problems in a file the agent touched do not. Setup asks whether to run ESLint at all.

**Formatting.** Prettier checks the changed files with the project's own settings and
`.prettierignore`. A file that was formatted before the change must stay formatted; a
file that was not is left alone. A new file must be formatted when the project keeps its
code formatted (judged from a sample of files the change did not touch).

**Snapshots.** A failing Jest snapshot is a failing test, and the report says how to
update it (`npx jest -u <file>`) if the UI was meant to change. The `.snap` diff is part
of the change, so the reviewer sees it; the tampering detector flags snapshot updates.

Problems look like this:

```text
[compile] src/components/Total.ts:3 Type 'string' is not assignable to type 'number'. (TS2322)
[lint] src/m.js:2 'unused' is assigned a value but never used. (no-unused-vars)
[test] __tests__/m.test.js:2 adds failed: Error: expect(received).toBe(expected) / Expected: 3 / Received: -1
[style] not formatted: run `npx prettier --write src/fresh.ts`
```

When `tsc` or ESLint finds code that does not compile, the tests and builds do not run.

**Nothing installs packages.** The checks never run `npm install` or `pod install`, so
they never change a lock file behind your back. If `node_modules` is missing, the checks
end as ENVIRONMENT and say which install command to run. The iOS build needs the pods
installed (`npx pod-install`).

Each run ends as PASS, FAIL or ENVIRONMENT, as on the other platforms. ENVIRONMENT means
the machine: no Node, packages never installed, a broken `tsconfig.json` base, no
Android SDK, pods missing, or a build that did not finish in time. Builds from all your
projects share one lock.

## React Native detectors

- **Translations**: a new string in the English translation file must be in every other
  language's file of the same group. Nested keys are compared as `home.title`, and
  i18next plural forms count once (`items_one` in English and `items_few` in Arabic are
  the same string).
- The detectors every platform shares also read JavaScript and TypeScript: hardcoded
  text in `<Text>`, right-to-left layout (`marginLeft`, `paddingRight`, `left:`), test
  tampering, secrets, store impact (Expo permissions and native settings in `app.json`),
  data migrations and the stack lock.

## Telemetry

The Expo CLI and Yarn 2+ send usage data by default. mobile-harness sets
`EXPO_NO_TELEMETRY=1` and `YARN_ENABLE_TELEMETRY=0` for its own commands and for every
agent it starts. The React Native CLI, npm, TypeScript, ESLint, Prettier and Jest send
none.

## Doctor

`mobile-harness doctor` shows the Node version and whether it fits the project's
`.nvmrc`, `.node-version` or `engines.node`, whether the lock file's package manager is
installed, whether packages are installed and which tool versions the checks use, the
Expo version and how its native folders are made, and on a Mac whether the pods match
`Podfile.lock`.

## Limits in v0.3

- Agent device tests, the smoke launch, crash capture and Maestro flows work for React
  Native apps: see [device testing](../device-testing.md#flutter-and-react-native).
- Yarn Plug'n'Play projects (no `node_modules`) are not checked yet: doctor explains how
  to switch to `nodeLinker: node-modules`.
- Vitest, Detox and other end-to-end tests are not run by the checks.
- The app must be at the repository root. An app in a monorepo subfolder is not
  detected yet; a hoisted `node_modules` above the app is found.
