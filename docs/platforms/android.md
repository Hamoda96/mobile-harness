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

A change to build logic (`settings.gradle`, `gradle.properties`, the version catalog,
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
JDK bundled with Android Studio), the Android SDK and `adb`.

## Device testing

You test on your device by default; the review pack lists what to try. The agent does not
use a device or an emulator unless you ask, and the guard asks you before it runs `adb`.

## Limits in v0.1

- Instrumented tests (`connectedAndroidTest`) are not run automatically.
- Gradle files are read with patterns, not evaluated: unusual build logic can hide a module
  dependency. Changes to build logic check every module to stay safe.
