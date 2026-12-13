# iOS

iOS is supported from v0.2. The checks run on a Mac with Xcode; on Linux or Windows the
project is still read, planned and reviewed, and the report says the build checks were
skipped.

## What setup detects

`mobile-harness setup project` reads the Xcode files directly, without running Xcode:

- the workspace or project, its targets (app, extensions, unit and UI tests) and the files
  each target builds, from classic groups or Xcode 16 synchronized folders,
- the dependencies between targets, including a test target's host app,
- shared schemes and their test plans (which test targets a scheme runs),
- local Swift packages and the targets that use them,
- XcodeGen (`project.yml`) or Tuist (`Project.swift`) when they generate the project,
- the minimum iOS version, SwiftUI or UIKit, XCTest or Swift Testing, CocoaPods, Swift
  Package Manager and the languages the app is translated into.

If there is more than one scheme, setup asks which one the checks build and test.
`mobile-harness scan` writes all of this to `.mobile-harness/understanding.md`.

## The project file

Agents never edit `project.pbxproj`: a wrong edit breaks the project for the whole team.
What that means depends on the project:

| Project | A new file |
|---|---|
| Synchronized folders (Xcode 16) | Joins the target of its folder by itself |
| XcodeGen or Tuist | Agents change the spec; the checks generate the project first |
| Classic groups | Is built only after you add it to a target in Xcode |

In a project with classic groups, a new source file that no target builds is a critical
finding. The Implementer either moves the code into an existing file, or reports the file
so you add it in Xcode. Xcode 16 can convert a group to a folder (right-click > Convert to
Folder), and then new files need nothing from you. Doctor suggests it.

## The checks

After every Implementer turn, on a Mac, mobile-harness runs these itself, for zero tokens:

| Check | Runs on |
|---|---|
| XcodeGen or Tuist generates the project | when the project uses one |
| SwiftLint, with the project's `.swiftlint.yml` | the changed Swift files |
| `xcodebuild build` on a simulator | the chosen scheme |
| `xcodebuild test -only-testing:<target>` | the test targets the change can affect |

A test target runs when its own files changed, or when it depends on a target whose files
changed (a unit test target depends on its host app). A change in a local Swift package
runs the package's tests and the tests of the targets that use it. UI test targets are
slow, so they run only when their own files change. A change to the build setup (the
project file, `.xcconfig`, `Package.swift`, `Package.resolved`, the Podfile, the spec)
runs every test of the scheme.

Problems come from the result bundle (`xcrun xcresulttool`), with a file and a line:

```text
[compile] Shop/Cart/CartView.swift:12 Cannot find 'total' in scope
[test] ShopTests/CartTests.swift:14 CartTests.testTotal() failed: XCTAssertEqual failed: ("3") is not equal to ("4")
[lint] Shop/Cart/CartView.swift:4 Force casts should be avoided (force_cast)
```

On Xcode older than 16, the same problems are read from the build log.

The checks use their own DerivedData folder under `~/.mobile-harness/state/ios/`, so they
never fight with the Xcode you have open. Builds from all your projects, Android and iOS,
share one lock.

Each run ends as PASS, FAIL or ENVIRONMENT, as on Android. ENVIRONMENT means the machine:
no Xcode selected, no simulator, a scheme that does not exist, packages that cannot be
resolved, or a macro or plugin that was never trusted in Xcode. mobile-harness never
skips Xcode's macro and plugin validation for you.

## Smoke launch (opt-in)

Turn it on in setup or with `mobile-harness config set device.smoke_launch true --scope
project`. After the iOS checks pass, mobile-harness builds the scheme's app for the
checks' simulator (an incremental build, in its own DerivedData), starts the simulator,
installs the app, opens it, waits `device.smoke_seconds` and looks for the app's crash
report. A crash goes back to the Implementer with the reason and the crashed thread, like
a failed test:

```text
[crash] The app crashed on launch on iPhone 17 (iOS 26.0): Shop/CartModel.swift:42: Fatal
error: Unexpectedly found nil while unwrapping an Optional value at CartModel.total.getter
(CartModel.swift:42)
```

It is skipped, with the reason, when the scheme has no app, no simulator is available,
the build for the simulator fails (for example signing), the simulator is busy with
another project, or the app cannot be installed or opened. It costs zero tokens: the
harness does it, not an agent.

## Crash capture (opt-in)

Turn it on with `device.crash_capture`. When a change is ready for you, mobile-harness
notes the time. When you say you tested it (`task tested --by user`), the crash reports
of the app and its extensions since that moment are read from this Mac, where every
simulator writes them (`~/Library/Logs/DiagnosticReports`). You see the reason and the
first line of your own code, and choose: fix it, or close anyway.

Two things to know:

- Open the app from the simulator's home screen, or run it from Xcode without the
  debugger. With the debugger attached, a crash stops in Xcode and no crash report is
  written.
- Crashes on an iPhone are not read yet. Xcode shows them in the Devices window.

## Agent device tests

When you ask, an agent tries the change on a simulator through agent-device and brings
back screenshots: see [device testing](../device-testing.md). mobile-harness builds the
app for the simulator that `ios.simulator` names (or an iPhone on the newest iOS),
installs it, and reads the app's crash reports from this Mac during the test. A physical
iPhone is not used yet: it needs signing that only you can set up.

## iOS detectors

Besides the general detectors (tests, secrets, privacy manifest, entitlements, Info.plist
permissions, Core Data and SwiftData migrations, new dependencies):

- a broken project file (merge conflict markers, or it no longer parses) is critical; any
  other change to it is shown to you,
- a new source file that no target builds (classic groups),
- a new string in a String Catalog (`.xcstrings`) or in `en.lproj/*.strings` without a
  translation for a language the app already has,
- a change to the minimum iOS version (build settings, `Package.swift`, Podfile),
- UIKit text set in code (`label.text = "..."`), and left or right anchors and alignment
  instead of leading and trailing. SwiftUI's `Text("...")` is localized by itself, so it
  is not flagged,
- snapshot tests switched to record mode (`record: true`, `isRecording = true`).

## Doctor

`mobile-harness doctor` checks that Xcode is selected and new enough, which simulator the
checks use, that the project file opens, the configured scheme, SwiftLint when it is
configured, XcodeGen or Tuist when the project needs them, and whether new files join
their targets by themselves. When the smoke launch or crash capture is on, it says they use
simulators.

## Settings

```toml
[ios]
scheme = ""      # the scheme checks build and test; "" means the app's scheme
simulator = ""   # a simulator name or UDID; "" means an iPhone on the newest iOS

[device]
smoke_launch = false   # open the app on the checks' simulator after the checks pass
smoke_seconds = 8      # how long the app runs in the smoke launch
crash_capture = false  # read the app's simulator crash reports while you test
```

## Limits in v0.2

- The checks need a Mac. Elsewhere they are skipped and the report says so.
- UI tests run only when their own files change.
- The smoke launch and crash capture use simulators. Crashes on an iPhone are not read
  yet.
- A test target that is not in the scheme's test action or test plan is not run.
- Without a shared scheme, the checks use the scheme Xcode makes for the app and run the
  test targets that depend on it. Share the scheme in Xcode to be exact.
