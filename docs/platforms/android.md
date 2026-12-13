# Android

Android is supported end to end in v0.1.

## What setup detects

`mobile-harness setup project` reads `settings.gradle(.kts)` and each module's build
file, without running Gradle:

- the modules and which ones are apps or libraries,
- the dependencies between modules,
- build types and product flavors (you pick the variant checks use),
- Compose or XML views, Hilt or Koin, Room, and other libraries in use,
- the translations in `res/values-*/strings.xml`.

`mobile-harness scan` writes this to `.mobile-harness/understanding.md`, which every agent
reads before it starts. Legacy code keeps its own style: a screen built with XML views is
not rewritten in Compose unless you ask.

## The checks

After every Implementer turn, mobile-harness runs Gradle itself, for zero tokens.

| Check | Runs on |
|---|---|
| Compile (`compile<Variant>Kotlin` or `compile<Variant>JavaWithJavac`) | changed modules and the modules that depend on them |
| Unit tests (`test<Variant>UnitTest`) | changed modules |
| Lint (`lint<Variant>`) | changed modules |
| Code style: ktlint, kotlinter, detekt or Spotless, when the project uses them | changed modules |
| Screenshot tests: Roborazzi, Paparazzi or Compose Preview Screenshot Testing, verify only | changed modules and their dependents, when UI files changed |

Each line can be turned off in `checks.definition_of_done`. A change to build logic (`settings.gradle`, `gradle.properties`, the version catalog,
`buildSrc` or included builds) checks every module. Builds from all your projects share
one lock, so two tasks never fight over the Gradle daemon.

The output is reduced to short problems with a file and a line, so the Implementer gets
what it needs to fix and not a thousand lines of log:

```text
[compile] feature/orders/src/main/java/.../OrdersScreen.kt:42 Unresolved reference 'EmptyState'.
[test] OrdersViewModelTest > empty list shows empty state failed
```

Each run ends as:

| Result | Meaning |
|---|---|
| PASS | Everything that ran passed |
| FAIL | A compile error, a failed test or a lint error: back to the Implementer |
| ENVIRONMENT | The machine, not the code: no SDK, wrong JDK, no network for dependencies. The task stops and `mobile-harness doctor` explains |
| SKIPPED | Nothing to check |

## Code style

Setup finds the style tools in the module build files, the root build file and the
convention plugins in `build-logic` or `buildSrc` (a root `apply false` only declares a
tool, so it does not count). They run with the checks, on the changed modules.

Only problems in the files the change touched go back to the Implementer. Old problems in
files nobody touched are listed as a note in the review pack, so an untidy codebase never
traps the team in a loop of fixing code it was not asked to touch. The same rule applies to
Android Lint. A style task Gradle does not know is skipped once, with a note.

## Screenshot tests

When the change touches UI files (`.kt`, `.java`, `.xml`, images or fonts), the screenshot
tests of the touched modules and the modules that depend on them run in verify mode after
the other checks pass. The result is shown to you and to QA; it does not fail the checks.

Agents never record new screenshots. An intended UI change and a regression look the same
to a tool, so you look at the images (the review pack names the folder) and record new ones
yourself when the change is right.

## Smoke launch (opt-in)

Turn it on in setup or with `mobile-harness config set device.smoke_launch true --scope
project`. After the checks pass, mobile-harness installs the build on your connected
device or emulator (`install<Variant>`), opens the app, waits `device.smoke_seconds` and
reads the device's crash log. A crash goes back to the Implementer with the stack trace,
like a failed test.

It is skipped, with the reason, when `adb` is missing, no device is connected, more than
one is connected (set `device.serial`), the device is busy with another project, or the
install fails. It costs zero tokens: the harness does it, not an agent.

## Crash capture (opt-in)

Turn it on with `device.crash_capture`. When a change is ready for you, mobile-harness
notes the device's clock. While you test, nothing runs in the background. When you say you
tested it (`task tested --by user`), the app's crashes since that moment are read from
the device and shown, with the exception and the first line of your own code. You choose:
fix it, or close anyway.

## Android detectors

Besides the general detectors, these read Android changes:

- a Room entity changed without a new database version and migration (critical),
- a renamed or removed saved-setting key or serialized name (existing users lose data),
- a new permission, an exported component, cleartext traffic or `debuggable` (critical for the last two),
- `minSdk`, `targetSdk` or `compileSdk` changes,
- new dependencies, and a second library for a job the project already does,
- a string added to `values/strings.xml` but missing from a translation,
- hardcoded UI text, colours outside the theme, and left or right instead of start or end.

## Doctor

`mobile-harness doctor` checks the Gradle wrapper, a JDK 17 or newer (it suggests the
JDK bundled with Android Studio), the Android SDK and `adb`. When the smoke launch or
crash capture is on, it also says which device they will use.

## Device testing

You test on your device by default; the review pack lists what to try. The agents do not
use a device or an emulator unless you ask, and the guard asks you before an agent runs
`adb`. The smoke launch and crash capture above are the harness's own zero-token steps,
and only run when you turn them on.

When you ask, an agent tries the change on your device or emulator through agent-device
and brings back screenshots: see [device testing](../device-testing.md). The harness
installs the build with Gradle's install task first, on the device that `device.serial`
names (or the only one connected), and reads the app's crashes during the test.

## Limits in v0.1

- Instrumented tests (`connectedAndroidTest`) are not run automatically.
- Gradle files are read with patterns, not evaluated: unusual build logic can hide a module
  dependency. Changes to build logic check every module to stay safe.
