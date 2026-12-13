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
   It holds the device for the whole test, so a smoke launch or another project's test
   waits instead of tapping at the same time.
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

## What the tester may and may not do

| May | May not |
|---|---|
| Open the app, look, tap, type, scroll, go back | Edit any file |
| Take screenshots and record a video, into its evidence folder | Save a file anywhere else |
| Switch dark mode, text size or language, then put them back | Uninstall, reinstall or install an app, clear the app's data, reset the keychain |
| Read the device list and capabilities | Use agent-device's cloud, connect to another computer, run saved scripts |
| Close the app at the end | Log in with an account it was not given, pay, send a message or an email |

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
- Flutter and React Native come with v0.3.
- Test accounts for apps that need a login come later in v0.2. Until then the tester
  stops at a login screen and says so.
