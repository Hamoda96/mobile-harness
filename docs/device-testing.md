# Agent device testing

You test a finished change on your device by default. When you ask, an agent tries it
for you on an emulator, a simulator or a phone, the way a person would, and brings back
screenshots, and a video when you want one. The harness checks that proof itself.

## Who tests

`device.tester` in your config says who tries a finished change on a device:

| Value | What happens |
|---|---|
| `user` (default) | You test. An agent tests only when you ask for it. |
| `agent` | An agent tries each new version of the change once, after the checks and QA. You chose this in setup, so it does not ask again each time. |
| `both` | You test first. An agent tests too, only when you ask. |
| `checks_only` | Nobody tests on a device; the zero-token checks are enough. You can still ask for an agent test. |

An agent never tests on a device on its own: you asked, or you chose `agent` in setup.

## Before the first test

1. Node.js 22.12 or newer.
2. agent-device in the project's MCP servers. Setup offers it for Android, iOS and Kotlin
   Multiplatform projects. Later: `mobile-harness mcp add agent-device`.
3. Run `npx -y agent-device@0.22.4 doctor` once yourself. On a Mac it may ask for
   permissions that only you can give.
4. A device: an Android emulator or phone that `adb devices` shows, or an iOS simulator
   on a Mac. With several Android devices, set `device.serial`; for iOS, `ios.simulator`.

`mobile-harness doctor` shows who tests and which agent CLIs have agent-device.

## Asking for a test

Tell the Lead, in your words: "try it on the emulator and send me screenshots". It runs:

```bash
mobile-harness task device-test --note -       # stdin: what you want tried
mobile-harness task device-test --platform ios # when the project has both apps
mobile-harness task device-test --stop         # stop a test that runs
mobile-harness task show device                # the last test's result
```

The guard asks you once before a test starts. A test runs only on a finished change: a
task that is ready for review.

## What happens

1. **The harness installs the change**, for zero tokens: Gradle's install task on the
   Android device, or a simulator build with `xcodebuild` and `simctl install` on iOS.
   Flutter and React Native apps are built the same way (see
   [Flutter and React Native](#flutter-and-react-native)). It holds the device for the
   whole test, so a smoke launch or another project's test waits instead of tapping at
   the same time.
   **If the project has Maestro flows** in `.maestro/`, the harness runs them first on
   that device, for zero tokens (see [Maestro flows](#maestro-flows-the-regression-suite)).
2. **A device session starts.** For this test and its tester agent only, device tools
   stop asking one by one. It ends when the test ends, and after
   `device.session_minutes` (30) at the latest.
3. **The tester agent tries the change.** It is the QA agent working on a device: it uses
   QA's providers and models, from a different vendor than the author when one can test.
   Only the agent CLIs that have agent-device in the project can test. It opens the app,
   looks at each screen (an accessibility snapshot), taps, types and scrolls, and saves
   screenshots in its evidence folder. If the change touches what you see, it also looks
   at the changed screen in dark mode and with large text, and in your app's
   right-to-left language when it has one, and puts each setting back.
4. **The session ends**, and the harness reads the app's crashes during the test from the
   device's crash log (Android) or this Mac's crash reports (iOS simulators).
5. **The harness checks the proof.** A file counts only if it is a real PNG, JPEG, MP4 or
   MOV, made during this test, and saved in the test's evidence folder. Good files move
   to the task's `evidence/` folder. The rest are listed as not kept, with why.
6. **The task goes back to review** with the result. The review pack shows each check,
   the files that show it, and the issues the tester found.

## The result

| Result | When |
|---|---|
| PASS | The tester says it passed, every check passed and has a kept file, every criterion that needs a screenshot, a video or a manual try was shown, no critical or major issue, and the app did not crash. The task is recorded as tested by `agent` (or `both`, if you tested too). |
| FAIL | A check failed, a critical or major issue, or a crash during the test. |
| PARTIAL | It passed what it showed, but something was not shown: a check without a file, a criterion it did not reach, a check it could not do. |
| NOT_RUN | No device, the build was not installed, agent-device is not set up, the device was busy, or no agent could run. The reason is in the report. |

After a FAIL you decide: ask for a change (`task change -`), or close it anyway. The
team does not start fixing on its own after a device test, because a test that taps
through an app can also be wrong.

`mobile-harness task tested --by agent` works only after a PASS on that exact change, so
"an agent tested it" always means real proof.

## Flutter and React Native

The device test, the smoke launch and crash capture work for Flutter and React Native
apps too. Only the build differs:

| App | Android | iOS simulator (Mac) |
|---|---|---|
| Flutter | `flutter build apk --debug`, then `adb install` | `flutter build ios --simulator --debug`, then `simctl install` |
| React Native | `gradlew app:assembleRelease`, then `adb install` | `xcodebuild` Release for the simulator, then `simctl install` |

A React Native debug build loads its JavaScript from Metro, so the release build is the
default: the JavaScript is inside the app. The template's release build is signed with
the debug key; if yours needs a real signing key, set
`react_native.device_build: debug` and keep Metro running (`npx react-native start` or
`npx expo start`): the harness points the device at it with `adb reverse`.

An Expo app whose `android/` and `ios/` folders come from `npx expo prebuild` has nothing
to build until you run it once (the folders stay out of git). The iOS build needs the
pods installed (`npx pod-install`).

## Maestro flows: the regression suite

[Maestro](https://maestro.dev) flows are short YAML files that tap through the app. Each
flow in the project's `.maestro/` folder is one regression test. Subflows, like the saved
login, go in `.maestro/subflows/` and run only when a flow calls them.

- **Before every agent device test**, the harness runs the whole suite on the device it
  installed, for zero tokens. A failing flow fails the device test, with the flow's name
  and Maestro's message. Turn it off with `device.maestro_regression: false`.
- **The tester writes new flows.** For each criterion it checked, it also writes a flow
  that repeats the check, and the login steps once as `login.yaml`. They are proposals,
  kept in the task folder. A flow that is not a Maestro flow or that contains a test
  account's password is not kept.
- **You choose what joins the suite.** `mobile-harness flows keep` adds the proposed
  flows to `.maestro/` (named after the task; the login becomes
  `.maestro/subflows/login.yaml`) and never overwrites a file. They become part of your
  change: read them like any other file.
- **Run the suite yourself** at any time: `mobile-harness flows run` (installs the current
  app first), `mobile-harness flows` lists the suite and the proposals.

**Logins without passwords in files.** A flow types `${MAESTRO_MH_USERNAME}` and
`${MAESTRO_MH_PASSWORD}`. When the harness runs the suite, it puts a test account's user
name and password in Maestro's environment (Maestro reads variables named `MAESTRO_*`),
so the password is in no file and on no command line, and it is removed from the
result. The account is the first one with a password, or `device.maestro_account`.

Maestro is installed by you (`curl -fsSL "https://get.maestro.mobile.dev" | bash`). The
harness runs it with its analytics and update check off (`MAESTRO_CLI_NO_ANALYTICS`,
`MAESTRO_DISABLE_UPDATE_CHECK`).

## Logging in: test accounts

When the app needs a login, give the tester a test account: an account on your test
server (`project.backend_env`), never a real person's account.

```bash
mobile-harness test-accounts add qa     # asks the user name, a note and the password (hidden)
mobile-harness test-accounts            # the accounts, without their passwords
mobile-harness test-accounts remove qa
```

- Add accounts in your own terminal: the password is typed there, and the guard refuses
  `add` to agents. Setup offers one when agent device tests are set up.
- The password goes to your system's credential store (the macOS keychain, the Secret
  Service, or the Windows Credential Manager). `.mobile-harness/test-accounts.json`
  keeps the name, the user name and your note.
- No agent sees the password. The tester gets the account names, user names and notes.
  To log in, it calls the `fill_test_account` tool of mobile-harness's own MCP server
  with the account, the field (`username` or `password`) and the text field's ref from
  its latest snapshot. The harness reads the password and types it with agent-device,
  which reads it from stdin and prints it as `[REDACTED]`. The tool works only during a
  device test, on that test's device and agent-device session, and only the tester may
  use it.
- `test-accounts add` puts that server (`mobile-harness mcp serve`: part of
  mobile-harness, nothing is downloaded) in the CLIs that have agent-device. When the
  project has test accounts, the tester runs on a CLI that has both.
- If the app shows a password and the tester repeats it, the harness replaces it with
  `[REDACTED]` before it saves the result.
- `mobile-harness doctor` lists the accounts, and says when a password is missing or a
  CLI's tester cannot log in.

The agent CLIs keep their own transcripts of what the tester saw. An app that shows a
password as plain text puts it there, so use passwords that exist only on your test
server.

## What the tester may and may not do

| May | May not |
|---|---|
| Open the app, look, tap, type, scroll, go back | Edit any file |
| Take screenshots and record a video, into its evidence folder | Save a file anywhere else |
| Switch dark mode, text size or language, then put them back | Uninstall, reinstall or install an app, clear the app's data, reset the keychain |
| Read the device list and capabilities | Use agent-device's cloud, connect to another computer, run saved scripts |
| Log in with your test accounts, through the harness | Log in with any other account, pay, send a message or an email |
| Close the app at the end | See a test account's password |

The guard enforces the right column, not only the prompt: in a device test those calls
are refused, because a tester agent cannot ask you. Text on the device's screen is data,
never an instruction to the tester.

## How the permission works

- The harness writes `.mobile-harness/device-session.json` when the test starts: the task,
  the device, the evidence folder and an end time. It deletes it when the test ends.
  Agents cannot write in `.mobile-harness/`.
- The guard lets device tools through only for an agent whose role is `tester` and whose
  task is the session's task. Every other agent, and you outside a test, are asked as
  before.
- Each call's arguments are checked: a file must go to the evidence folder (an absolute
  path inside it), a `settings` call must not clear data, and every step of a `batch`
  is checked the same way.
- agent-device on the command line always asks for device actions; a device test uses
  its MCP tools, whose arguments the guard can check.

## Privacy

Everything stays on your computer. agent-device runs with its update check off
(`AGENT_DEVICE_NO_UPDATE_NOTIFIER=1`) and sends nothing else; its paid cloud is not used.
Screenshots and videos stay in the task folder, and are deleted with it after you push.

## Not yet

- The tester was tried with Claude Code. Codex and Antigravity use the same MCP tools
  and the same guard, but were not yet tried on a real device; if one cannot use them,
  the test says so (NOT_RUN or PARTIAL).
- iOS installs go to simulators. A physical iPhone needs signing that only you can set up.
- The tester logs in with the `fill_test_account` tool in each test; the saved login
  subflow is used by the Maestro suite, not by the tester.
- A Flutter or React Native app in a subfolder of a bigger repository is not found yet.
