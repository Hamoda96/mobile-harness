+++
id = "mvvm"
platform = "flutter"
name = "MVVM (Flutter's official guide)"
summary = "Views and ChangeNotifier view models in the UI layer; repositories and services in the data layer."
fits = "New Flutter apps and most teams. Flutter's architecture guide and its Compass sample use it."
recommended = true
order = 1
sources = [
  "https://docs.flutter.dev/app-architecture/recommendations",
  "https://docs.flutter.dev/app-architecture/case-study",
  "https://github.com/flutter/samples/tree/main/compass_app",
]
checked = "2026-12-12"
+++

## Folders

From Flutter's case study (the Compass app):

```text
lib/
  ui/core/                      shared widgets and themes
  ui/<feature>/view_models/     <feature>_viewmodel.dart
  ui/<feature>/widgets/         <feature>_screen.dart and its widgets
  domain/models/                immutable app models
  data/repositories/            abstract repositories and their implementations
  data/services/                API clients and local storage
  routing/                      go_router setup
  utils/                        commands, Result type
test/                           mirrors lib/
testing/                        fakes shared by tests
```

## Rules for agents

- One view model per screen, extending `ChangeNotifier`. The view rebuilds with `ListenableBuilder` or the project's equivalent.
- No logic in widgets: they render view model state and call its commands or methods.
- User actions are commands (the guide's `Command0`/`Command1`, or the project's own), so running, error and done states show without extra flags.
- Repositories are the source of truth: an abstract class and its implementations. View models call repositories, never services or HTTP directly.
- A service wraps one data source (an API, local storage, a plugin) and holds no state.
- Return errors as a `Result` (ok or error) from repositories, as the guide's sample does, or follow the project's error type.
- Models are immutable (freezed or built_value, if the project uses one).
- Use the project's dependency injection (the guide uses `provider`). No global singletons for repositories.
- Navigate with go_router, or the router the project uses.
- Add use cases (a domain layer) only when several view models share logic or it is complex.
- Test view models with fake repositories, and widgets with fake view models. Shared fakes go in testing/ if the project has it.
- User-facing text goes through the project's localization (ARB files) with every language. Use start and end (`EdgeInsetsDirectional`), never left and right.

## How the scan recognizes it

- Classes that extend or mix in `ChangeNotifier`.
