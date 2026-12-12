+++
id = "riverpod"
platform = "flutter"
name = "Riverpod, feature-first"
summary = "Feature folders with data, domain, application and presentation layers; Riverpod providers do dependency injection and state."
fits = "Teams that want less boilerplate than Bloc, with compile-safe providers."
recommended = false
order = 3
sources = [
  "https://riverpod.dev/docs/whats_new",
  "https://codewithandrea.com/articles/flutter-app-architecture-riverpod-introduction/",
]
checked = "2026-12-12"
+++

## Folders

```text
lib/src/
  features/<feature>/
    data/           repositories and data sources
    domain/         models
    application/    services that combine repositories (optional)
    presentation/   widgets and controllers (Notifier or AsyncNotifier)
  common_widgets/, routing/, utils/
```

## Rules for agents

- A screen's state and logic live in a controller: a `Notifier` or `AsyncNotifier` (with `@riverpod` code generation if the project uses it).
- Widgets are `ConsumerWidget` (or `HookConsumerWidget` if the project uses hooks). Use `ref.watch` in build, `ref.read` in callbacks and `ref.listen` for one-off reactions.
- Repositories are exposed through providers and read by controllers. Widgets never call repositories directly.
- Handle every `AsyncValue` state: loading, error and data, with the project's shared widgets for them.
- No `BuildContext` in providers or controllers.
- Follow the Riverpod version the project uses (Riverpod 3 changed several APIs). Do not mix generated and hand-written providers in one file.
- Never edit `.g.dart` or `.freezed.dart` files. Change the source and let code generation rebuild them.
- Keep each feature's layers in its own folder. Shared code goes in the common folders.
- Test controllers with a `ProviderContainer` and fake overrides, and widgets with `ProviderScope` overrides.
- User-facing text goes through the project's localization with every language. Use `EdgeInsetsDirectional`, never left and right.

## How the scan recognizes it

- `@riverpod` providers, or classes that extend `Notifier`, `AsyncNotifier` or `StateNotifier`.
