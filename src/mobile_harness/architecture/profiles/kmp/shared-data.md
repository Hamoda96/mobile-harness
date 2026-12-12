+++
id = "shared-data"
platform = "kmp"
name = "Shared data and domain only"
summary = "Only repositories, models and use cases are shared; each platform keeps its own ViewModels and UI."
fits = "Adding KMP to an existing app step by step, with the lowest risk."
recommended = false
order = 3
sources = [
  "https://kotlinlang.org/docs/multiplatform/kmp-for-ios.html",
]
checked = "2026-12-12"
+++

## Folders

```text
shared/src/commonMain/kotlin/
  data/        repositories, network, database
  domain/      models and use cases
androidApp/    Android ViewModels and UI (the Android profile)
iosApp/        iOS view models and UI (the iOS profile)
```

## Rules for agents

- Shared code holds repositories, data sources, models and use cases. It never holds UI state or ViewModels.
- Android code follows the Android profile, and iOS code the iOS profile, chosen for this project.
- Expose shared APIs as `suspend` functions and `Flow`, and follow the project's bridge for Swift (SKIE, KMP-NativeCoroutines or wrappers).
- Keep the shared API easy to call from Swift: simple types, no generics in public signatures Swift must call.
- No `android.*` or `java.*` imports in `commonMain`.
- When logic moves from one platform into shared code, use the shared version from both apps. Do not keep two copies.
- Use only multiplatform libraries in `commonMain` (Ktor, kotlinx.serialization, SQLDelight or Room, DataStore).
- Use a multiplatform DI library or plain constructors in shared code.
- Test shared code in `commonTest`.
- A change to shared code must compile for Android and iOS.

## How the scan recognizes it

- Code in `commonMain` with no ViewModels and no `@Composable` code.
