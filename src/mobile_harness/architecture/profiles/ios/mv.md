+++
id = "mv"
platform = "ios"
name = "Model-View (no view models)"
summary = "SwiftUI views read @Observable models and stores from the environment; there are no per-screen view models."
fits = "Small and medium SwiftUI-first apps that want the least code."
recommended = false
order = 2
sources = [
  "https://developer.apple.com/documentation/swiftui/managing-model-data-in-your-app",
  "https://developer.apple.com/documentation/observation",
]
checked = "2026-12-12"
+++

## Folders

```text
Features/<Name>/<Name>View.swift   SwiftUI views
Models/                            @Observable models and stores (shared state and logic)
Services/                          API clients and persistence behind protocols
```

## Rules for agents

- State and logic live in `@Observable` models or stores (iOS 17 or newer), not in views.
- Inject shared models with `.environment(model)` and read them with `@Environment(Model.self)`. Local view state uses `@State`.
- Keep views small and build them from subviews. No networking or persistence calls in a view.
- Services sit behind protocols and reach models through `init` or the environment.
- Use async/await, and start loading in `.task {}`.
- Models that drive the UI are `@MainActor`, and values that cross actors are `Sendable`.
- Model loading, empty and error states explicitly.
- Follow the project's navigation (NavigationStack with a path, or a router).
- User-facing text goes in the String Catalog with every language. Use leading and trailing, never left and right.
- Test models with fake services; test views with previews or UI tests, as the project does.
- Do not add view models to existing screens unless the task asks.

## How the scan recognizes it

- SwiftUI views that read `@Environment(Model.self)` or use `@Bindable`, in a project with no view model classes.
