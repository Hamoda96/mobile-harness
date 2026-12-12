+++
id = "tca"
platform = "ios"
name = "The Composable Architecture (TCA)"
summary = "Each feature is a @Reducer with State, Action and effects; the view observes a Store."
fits = "Bigger teams and long-lived apps that want strict structure and exhaustive tests. It costs more code and learning."
recommended = false
order = 3
sources = [
  "https://github.com/pointfreeco/swift-composable-architecture",
]
checked = "2026-12-12"
+++

## Folders

```text
Features/<Name>/
  <Name>Feature.swift   @Reducer: State, Action, body, effects
  <Name>View.swift      takes a StoreOf<<Name>Feature>
Dependencies/           @DependencyClient clients (API, persistence, clock)
```

## Rules for agents

- Each feature is a `@Reducer` with an `@ObservableState struct State`, an `enum Action` and a `body`.
- Views hold `let store: StoreOf<Feature>`, read state from it and send actions. No logic in views.
- Side effects run in `.run { send in ... }` effects and report back with actions. Reducers do no I/O directly.
- Use dependencies through `@Dependency`. Define new clients with `@DependencyClient`, with live, preview and test values.
- Compose child features with `Scope`, `ifLet` or `forEach`, and navigation with `@Presents` or `StackState`, as the project does.
- Use the TCA version the project pins (Package.resolved). Do not upgrade it as part of a feature.
- Name actions after what happened (`saveButtonTapped`, `profileResponse`), as TCA recommends.
- Every new reducer gets `TestStore` tests for its actions and effects (exhaustive, unless the project uses non-exhaustive tests).
- User-facing text goes in the String Catalog with every language. Use leading and trailing, never left and right.
- Screens outside TCA keep their style unless the task asks to migrate them.

## How the scan recognizes it

- `import ComposableArchitecture`, or types marked `@Reducer`.
