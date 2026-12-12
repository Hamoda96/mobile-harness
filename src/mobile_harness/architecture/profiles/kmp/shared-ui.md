+++
id = "shared-ui"
platform = "kmp"
name = "Shared UI with Compose Multiplatform"
summary = "Screens, ViewModels and data live in commonMain with Compose Multiplatform; the Android and iOS apps are thin entry points."
fits = "Teams that want one UI codebase for Android and iOS. Compose Multiplatform for iOS is stable since 2025."
recommended = true
order = 1
sources = [
  "https://kotlinlang.org/docs/multiplatform/kmp-for-ios.html",
  "https://developer.android.com/kotlin/multiplatform/viewmodel",
]
checked = "2026-12-12"
+++

## Folders

```text
composeApp/ (or shared/)
  src/commonMain/kotlin/<feature>/   screens, ViewModels, UI state
  src/commonMain/composeResources/   strings, images, fonts
  src/androidMain/, src/iosMain/     only code that needs a platform API
  src/commonTest/                    shared tests
data or core modules (commonMain)    repositories, network, database
iosApp/                              the Xcode app that hosts the Compose UI
```

## Rules for agents

- New screens, ViewModels and UI state go in `commonMain`. Code goes in `androidMain` or `iosMain` only when it needs a platform API, behind an interface or `expect`/`actual`.
- No `android.*`, `java.*` or `platform.*` imports in `commonMain`.
- Use the multiplatform ViewModel (`androidx.lifecycle:lifecycle-viewmodel` 2.8 or newer) and the navigation library the project already uses.
- Shared ViewModels follow the Android profile chosen for this project (MVVM with unidirectional data flow, or MVI).
- Use a multiplatform DI library (Koin, Metro, kotlin-inject or the project's choice). Hilt does not work in `commonMain`.
- Strings, images and fonts go in Compose Multiplatform resources, with every translation.
- Data code uses the multiplatform libraries the project already has (Ktor, kotlinx.serialization, SQLDelight or Room, DataStore).
- The iosApp Xcode project only hosts the Compose UI. Do not add Swift screens unless the task asks.
- Shared logic gets tests in `commonTest` (kotlin.test), so they run for every target.
- A change must compile for Android and iOS, not only for Android.

## How the scan recognizes it

- `@Composable` code in `commonMain`.
