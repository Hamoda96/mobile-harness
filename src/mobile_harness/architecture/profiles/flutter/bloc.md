+++
id = "bloc"
platform = "flutter"
name = "Bloc and Cubit, layered"
summary = "A Bloc or Cubit per feature with explicit states; data clients and repositories as separate layers (Very Good Ventures style)."
fits = "Bigger teams that want strict structure and well-tested state."
recommended = false
order = 2
sources = [
  "https://bloclibrary.dev/architecture/",
  "https://engineering.verygood.ventures/architecture",
]
checked = "2026-12-12"
+++

## Folders

```text
lib/<feature>/
  bloc/   <feature>_bloc.dart, <feature>_event.dart, <feature>_state.dart (or cubit/)
  view/   <feature>_page.dart (provides the bloc), <feature>_view.dart (renders it)
packages/
  <name>_api/          data clients (HTTP, storage)
  <name>_repository/   repositories that combine clients
```

## Rules for agents

- Each feature has a Bloc (events and states) or a Cubit (methods and states). Use a Cubit unless events need transforming or tracing.
- States are immutable (Equatable or freezed, as the project does). Emit new states; never change one.
- Blocs depend only on repositories: never on API or storage clients, and never on Flutter (`BuildContext`, widgets).
- Repositories combine data clients, one repository per domain, and do not depend on each other.
- The page provides the bloc with `BlocProvider`. The view renders with `BlocBuilder` or `BlocSelector` and reacts with `BlocListener`.
- Repositories are provided with `RepositoryProvider` (or the project's DI) near the app root.
- Blocs do not call other blocs. Coordinate in the presentation layer or through a shared repository.
- Follow the project's naming for events (past tense, like `LoginSubmitted`) and states.
- Test blocs with `bloc_test`, repositories and clients with unit tests, and widgets with mocked blocs.
- User-facing text goes through the project's localization with every language. Use `EdgeInsetsDirectional`, never left and right.
- New features follow the existing feature folders. Do not move existing features.

## How the scan recognizes it

- Classes that extend `Bloc` or `Cubit`.
