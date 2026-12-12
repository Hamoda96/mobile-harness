+++
id = "mvi"
platform = "android"
name = "MVI-flavored MVVM"
summary = "One immutable UI state, a sealed Intent type and one onIntent() entry per screen; one-off effects for navigation and messages."
fits = "Complex screens, and teams that want every user action in one place for logging and tests."
recommended = false
order = 2
sources = [
  "https://developer.android.com/topic/architecture/ui-layer/events",
  "https://proandroiddev.com/the-state-of-android-architecture-googles-udf-vs-the-real-world-mvi-flavored-mvvm-9628dd4e45ff",
]
checked = "2026-12-12"
+++

## Folders

For new features. Keep the project's own module layout when it has one.

```text
feature/<name>/
  <Name>Screen.kt        renders the state and sends intents
  <Name>ViewModel.kt     fun onIntent(intent: <Name>Intent)
  <Name>Contract.kt      <Name>UiState, sealed <Name>Intent, sealed <Name>Effect (if used)
data/<area>/
  <Area>Repository.kt    the only way to the data
```

## Rules for agents

- Each screen has one immutable `XUiState`, a `sealed interface XIntent` with one case per user action, and one public entry point `fun onIntent(intent: XIntent)`. Use the names the project already uses (Intent, Action or Event; onIntent, onAction, onEvent, handle or dispatch).
- Handle every intent in one `when`, and build the next state with `_state.update { it.copy(...) }`. No other public functions change state.
- Expose `StateFlow<XUiState>`. The UI collects it with `collectAsStateWithLifecycle()`, renders it and sends intents; it never changes state.
- One-off effects (navigate, show a message) follow the existing screens: if they use an Effect channel, send effects through it and collect them in a lifecycle-aware effect; otherwise keep them in the state and clear them after use, as Google advises.
- Keep the state update pure. I/O runs in `viewModelScope.launch` and reports back with a state update.
- Keep state, intents and effects together in a contract file if the project does.
- ViewModels call repositories or use cases, never network or database libraries directly.
- No Android framework types in ViewModels. Extend `ViewModel`, not `AndroidViewModel`.
- Use constructor injection with the project's DI.
- If the project uses an MVI library or base class (Orbit, MVIKotlin, a base MviViewModel), use it the way the existing screens do.
- Test by sending intents and checking the sequence of states (and effects), with fakes for repositories.
- Screens written in plain MVVM keep their style unless the task asks to migrate them.

## How the scan recognizes it

- A ViewModel with a single intent entry point (`onIntent`, `onAction`, `onEvent`, `handleIntent`, `dispatch`), a sealed Intent or Action type, an Orbit `ContainerHost`, or a `reduce` block.
