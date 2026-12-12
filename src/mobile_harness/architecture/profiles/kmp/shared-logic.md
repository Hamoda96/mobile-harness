+++
id = "shared-logic"
platform = "kmp"
name = "Shared logic with native UI"
summary = "ViewModels and everything below them are shared in commonMain; Android uses Compose and iOS uses SwiftUI."
fits = "Teams that want native UI on each platform but one implementation of state and logic."
recommended = false
order = 2
sources = [
  "https://kotlinlang.org/docs/multiplatform/kmp-for-ios.html",
  "https://developer.android.com/kotlin/multiplatform/viewmodel",
]
checked = "2026-12-12"
+++

## Folders

```text
shared/
  src/commonMain/kotlin/<feature>/   ViewModels, UI state, use cases
  src/commonMain/kotlin/data/        repositories, network, database
  src/iosMain/                       helpers Swift needs (for example ViewModel lookup)
androidApp/                          Compose screens over the shared ViewModels
iosApp/                              SwiftUI views over the shared ViewModels
```

## Rules for agents

- State and logic go in shared ViewModels in `commonMain`. Compose and SwiftUI views only render state and send events.
- Use the multiplatform androidx ViewModel. On iOS, create and clear it the way the project already does (an owner tied to the screen).
- iOS observes shared flows the way the project already does (SKIE, KMP-NativeCoroutines or a wrapper). Do not add a second bridge.
- Design the shared public API for Swift: no generic ViewModel lookups from Swift, simple sealed types, `StateFlow` for state.
- No `android.*` or `java.*` imports in `commonMain`. Platform needs go behind interfaces.
- Shared ViewModels follow the Android profile chosen for this project (MVVM with unidirectional data flow, or MVI).
- Use a multiplatform DI library (Koin, Metro, kotlin-inject or the project's choice). Hilt does not work in `commonMain`.
- Test shared ViewModels in `commonTest`.
- A change to shared code must compile for Android and iOS.
- SwiftUI views keep the project's style. Do not add Swift view models for shared screens.

## How the scan recognizes it

- ViewModel classes in `commonMain` and no `@Composable` code there.
