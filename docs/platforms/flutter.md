# Flutter

Flutter is supported from v0.3. The checks run wherever Flutter runs (macOS, Linux,
Windows); only the iOS build of the app's own iOS code needs a Mac.

## What setup detects

`mobile-harness setup project` reads the project's files, without running Flutter:

- the app (a `pubspec.yaml` at the repository root that depends on the Flutter SDK) and
  every other Dart package in the repository: a monorepo's packages, pub workspace
  members, plugin examples,
- the Flutter SDK the checks use: FVM's link (`.fvm/flutter_sdk`), FVM itself when
  `.fvmrc` pins a version, or `flutter` on your PATH,
- translations: the ARB files, with `l10n.yaml` (or Flutter's defaults, `lib/l10n` and
  `app_en.arb`),
- code generation with build_runner (freezed, json_serializable, riverpod_generator and
  others), golden tests, and the app's own Android and iOS folders.

`mobile-harness scan` writes this to `.mobile-harness/understanding.md`, with what agents
must do after a change: `flutter pub get` after `pubspec.yaml` (the new `pubspec.lock` is
part of the change), `flutter gen-l10n` after the ARB files, and
`dart run build_runner build --delete-conflicting-outputs` after annotated code. With
FVM, these are written as `fvm flutter` and `fvm dart`.

## The checks

After every Implementer turn, mobile-harness runs these itself, for zero tokens:

| Check | Runs on | Fails the checks |
|---|---|---|
| `dart analyze` | the whole project | an error in code the change reaches; a warning or lint on a line the change added |
| `dart format` | the changed Dart files | a file the change left unformatted (see below) |
| `flutter test` | the tests the change reaches | a failing test, or a test file that does not compile |
| `flutter build apk --debug` | when `android/` code changed | a Kotlin, Java or Gradle error |
| `flutter build ios --simulator --debug` | when `ios/` code changed, on a Mac | a Swift or Xcode error |

**Which code a change reaches.** mobile-harness reads the `import`, `export` and `part`
lines of every Dart file (including `package:` imports between your own packages and
conditional imports). A change reaches its own files and every file that uses them,
directly or through others. A test file runs when it reaches a changed file. A change to
an ARB file reaches the files that import the generated translations.

**Errors that were there before.** An analyzer error in a file the change cannot reach
did not come from this change. It is reported as a note, and does not fail the checks.
When `pubspec.yaml`, `pubspec.lock`, `analysis_options.yaml` or another setup file of a
package changes, every error in that package counts, and all its tests run. So do all
tests when more than 30 files changed.

**Lints count only on new lines.** A warning or an info on a line the change added fails
the checks (as `flutter analyze` does by default); old warnings in a file the agent
touched do not. Setup asks whether to run the Dart lints at all.

**Formatting.** `dart format` checks the changed files with the project's own settings
(page width from `analysis_options.yaml`). A file that was formatted before the change
must stay formatted. A file that was not formatted before is left alone. A new file must
be formatted when the project keeps its code formatted (judged from a sample of files the
change did not touch). Generated files (`*.g.dart`, `*.freezed.dart` and others) are
skipped.

**Golden tests are shown, never enforced**, as on Android. When a golden image differs,
the report says which tests and where the pictures are: they are moved out of the
repository to `~/.mobile-harness/state/flutter/`, so the change stays exactly as it was
checked. Only you record new goldens (`flutter test --update-goldens`), after you have
looked; the tampering detector flags an agent that tries.

Problems look like this:

```text
[compile] lib/src/cart/cart_view.dart:12 Undefined name 'total'. (undefined_identifier)
[lint] lib/src/cart/cart_view.dart:30 The value of the local variable 'unused' isn't used. (unused_local_variable)
[test] test/cart_test.dart:14 total failed: Expected: <4> / Actual: <3>
[style] not formatted: run `dart format lib/src/cart/cart_view.dart`
```

When the analyzer finds errors, the tests and builds do not run: they could not compile.

**Nothing runs `pub get`.** The checks use `--no-pub`, so they never change
`pubspec.lock` or download packages behind your back. If the packages were never fetched
on this computer, the checks end as ENVIRONMENT and ask you to run `flutter pub get`. If
the change added a package without running `pub get`, the analyzer's "Target of URI
doesn't exist" error says to run it.

Each run ends as PASS, FAIL or ENVIRONMENT, as on Android and iOS. ENVIRONMENT means the
machine: no Flutter, packages never fetched, no Android SDK, CocoaPods missing, or a
build that did not finish in time. Builds from all your projects share one lock.

## Flutter detectors

- **Translations**: a new string in the template ARB file (`app_en.arb`, or the one
  `l10n.yaml` names) must be in every other ARB file beside it. Without `l10n.yaml`, the
  English file is the template (`intl_en.arb` with flutter_intl).
- The detectors every platform shares also read Dart: hardcoded text, right-to-left
  layout (`EdgeInsets.only(left:)`, `Alignment.centerLeft`), test tampering (golden
  images, `--update-goldens`), secrets, store impact, data migrations and the stack lock
  (a second state management library next to Bloc, Riverpod, Provider or GetX).

## Telemetry

Flutter and Dart collect usage analytics, and Flutter reports them on CI machines when an
AI agent runs it. mobile-harness sets `FLUTTER_SUPPRESS_ANALYTICS=true` and
`DASH__SUPPRESS_ANALYTICS=true` for its own Flutter and Dart commands and for every agent
it starts, so nothing is reported from a task.

## Doctor

`mobile-harness doctor` shows the Flutter version and where it comes from, warns when the
SDK differs from the version FVM pins, and lists the packages whose dependencies were
never fetched.

## Limits in v0.3

- Agent device tests, the smoke launch, crash capture and Maestro flows work for Flutter
  apps: see [device testing](../device-testing.md#flutter-and-react-native).
- Integration tests (`integration_test/`) need a device and are not run by the checks.
- The app must be at the repository root. A Flutter app in a subfolder of a bigger
  repository is not detected yet.
