# Kotlin Multiplatform

Kotlin Multiplatform (KMP) is supported from v0.2. A KMP project is a Gradle project with
shared modules, often with an Xcode app that builds the shared code as a framework.
mobile-harness checks each change on the platforms it reaches: Android, JVM and web
targets on any computer, Apple targets on a Mac.

## What setup detects

`mobile-harness setup project` reads the Gradle files without running Gradle:

- the shared modules: a module that applies the Kotlin Multiplatform plugin, or has a
  `src/commonMain` folder (a convention plugin applies it),
- each module's targets, from its build file: `androidTarget()`, the Android-KMP library
  plugin (`kotlin { android { } }`, or `androidLibrary { }` before AGP 8.12), `jvm()`
  (also named, like `jvm("desktop")`), `js()`, `wasmJs()`, the iOS, macOS, tvOS and
  watchOS targets, and the Linux, Windows and Android native targets,
- when a convention plugin declares the targets, they are guessed from the module's
  source set folders (`androidMain`, `jvmMain`, `desktopMain`, `jsMain`, `wasmJsMain`,
  `iosMain`, `appleMain`, `macosMain`),
- whether the Xcode app builds the shared framework: the Gradle run script
  (`embedAndSignAppleFrameworkForXcode`), the CocoaPods plugin, or a Podfile `:path` to
  the shared module.

The Android app is read as on [Android](android.md), and the Xcode app as on
[iOS](ios.md). Setup asks once which architecture new shared code follows; the profiles
are in [Architecture profiles](../architecture-profiles.md).

## Which targets a change reaches

A change is checked on the targets its source set is compiled for:

| Source set | Targets |
|---|---|
| `commonMain`, or the module's build file | every target of the module |
| `androidMain` | Android |
| `iosMain`, `appleMain`, `nativeMain` | the iOS targets, all Apple targets, all native targets |
| `jvmMain`, or a named target's set such as `desktopMain` | that target |
| `jsMain`, `wasmJsMain`, `webMain` | the web targets |

A source set with a name the harness does not know (a custom one such as `mobileMain`)
counts as shared: every target.

## The checks

After every Implementer turn, mobile-harness runs Gradle itself, for zero tokens:

| A change in | Compiles | Runs the tests of |
|---|---|---|
| shared code (`commonMain`) | every target this computer can build | one fast target: JVM, else Android host tests |
| a platform source set (`iosMain`, `androidMain`...) | that platform's targets | those targets, when this computer can run them |
| a module that uses the changed one | the platforms the change reached | none |

- On a Mac, one target per Apple system is built: the simulator target for the Mac's
  processor (`iosSimulatorArm64` on Apple silicon, `iosX64` on Intel), the one Xcode and
  the tests use. iOS tests run on it (`iosSimulatorArm64Test`).
- Android host tests are `testAndroidHostTest` with the Android-KMP library plugin, and
  `test<Variant>UnitTest` with `androidTarget()`. Device tests (`androidDeviceTest`,
  `androidInstrumentedTest`) need a device and are not run.
- Android Lint runs on changed modules that use `androidTarget()` with the Android
  library plugin.
- An Android app that uses a shared module is compiled when the change reaches Android or
  JVM code. A change only in `iosMain` leaves it alone.
- Task names follow the Kotlin and Android Gradle plugins. When Gradle does not know a
  name (for example for a target set in a convention plugin), that task is skipped, the
  others run, and the report says which were skipped.

Problems are read from the Gradle output, with a file and a line, as on Android. The
build is shown as "Gradle" in the review pack.

## Off a Mac

Apple targets compile only on a Mac. On Linux or Windows the checks compile every other
target, and the review pack and QA get a line such as:

```text
Apple targets were not compiled here, they need a Mac: :shared (iosX64, iosArm64, iosSimulatorArm64).
```

The `expect` and `actual` check below still covers the iOS side.

## The Xcode app

When a change reaches Apple targets and the Xcode app builds the shared framework, the
iOS checks build the app too, even if no Swift file changed (the reason shown is "shared
Kotlin code changed"). That catches Swift code that no longer matches the shared API. Like
every iOS check, it needs a Mac.

## expect and actual

A new `expect` declaration needs an `actual` for every target its source set reaches. A
missing one is a critical finding, and it goes back to the Implementer with the targets
that miss it:

```text
[kmp] shared/src/commonMain/kotlin/Platform.kt:3: `expect` platformName has no `actual` for: iosX64, iosArm64, iosSimulatorArm64, desktop.
```

Only new `expect` declarations in main code are checked; older ones and test code are
left alone. Off a Mac, this is the only check that sees a missing iOS `actual`.

## Doctor

`mobile-harness doctor` checks the Gradle wrapper and the JDK as on Android, lists the
shared modules and their targets, says when this computer cannot compile the Apple
targets, and whether the Xcode app builds the shared framework.

## Settings

KMP uses the Android and iOS settings:

```toml
[project]
variant = "debug"   # the Android build variant of androidTarget() modules

[ios]
scheme = ""         # the Xcode app's scheme; "" means the app's scheme
```

## Limits in v0.2

- Apple targets compile only on a Mac. Elsewhere they are skipped, and the report says
  which.
- Linux, Windows and Android native targets are not checked.
- A change in shared code runs the tests of one fast target (JVM or Android). iOS tests
  run when an iOS source set changes.
- Web targets are compiled, but their tests (which need a browser) are not run.
- The task names of the Android-KMP library plugin (`compileAndroidMain`,
  `testAndroidHostTest`) and targets set only in a convention plugin are guessed. A name
  Gradle does not know is skipped with a note.
