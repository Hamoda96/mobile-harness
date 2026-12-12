+++
id = "mvvm-observable"
platform = "ios"
name = "MVVM with @Observable"
summary = "An @Observable view model per screen, owned by its SwiftUI view; services and repositories behind protocols; async/await."
fits = "Most SwiftUI apps and teams. It is the most common iOS choice today."
recommended = true
order = 1
sources = [
  "https://developer.apple.com/documentation/swiftui/migrating-from-the-observable-object-protocol-to-the-observable-macro",
  "https://developer.apple.com/documentation/observation",
]
checked = "2026-12-12"
+++

## Folders

```text
Features/<Name>/
  <Name>View.swift          SwiftUI view: renders state, calls the view model
  <Name>ViewModel.swift     @Observable @MainActor final class
Services/ or Data/          API clients, repositories, persistence (protocols and implementations)
Models/                     plain value types
```

## Rules for agents

- One view model per screen: `@Observable @MainActor final class XViewModel` (iOS 17 or newer). If the deployment target is older, use `ObservableObject` with `@Published`, like the existing code.
- The view owns its view model with `@State`. Child views get it as a plain property, or with `@Bindable` when they need bindings.
- Views render state and call view model methods. No networking, persistence or business logic in views.
- View models get services and repositories through `init`, typed as protocols, or through the project's DI.
- Use async/await. Start loading in `.task {}` so it is cancelled with the view; no completion handlers in new code.
- Follow Swift 6 concurrency: view models are `@MainActor`, and values that cross actors are `Sendable`.
- Model loading, empty and error states explicitly (an enum or separate properties) and show each one.
- Navigation follows the project's pattern (NavigationStack with a path, a router or coordinators). No navigation logic in leaf views.
- User-facing text goes in the String Catalog (or Localizable.strings) with every language. Use leading and trailing, never left and right.
- Test view models with fake services, using Swift Testing or XCTest as the project does.
- Screens built with UIKit or ObservableObject keep their style unless the task asks to migrate them.

## How the scan recognizes it

- Classes named `*ViewModel` that use `@Observable` or `ObservableObject`.
