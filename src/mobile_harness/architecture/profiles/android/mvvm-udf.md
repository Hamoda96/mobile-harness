+++
id = "mvvm-udf"
platform = "android"
name = "MVVM with unidirectional data flow"
summary = "A ViewModel per screen exposes one StateFlow of UI state; the UI calls ViewModel functions for events."
fits = "New apps and most teams. It is Google's recommended architecture."
recommended = true
order = 1
sources = [
  "https://developer.android.com/topic/architecture/recommendations",
  "https://developer.android.com/topic/architecture/ui-layer",
  "https://github.com/android/nowinandroid",
]
checked = "2026-12-12"
+++

## Folders

For new features. Keep the project's own module layout when it has one.

```text
feature/<name>/
  <Name>Screen.kt        route composable (gets the ViewModel) and stateless content
  <Name>ViewModel.kt     exposes StateFlow<<Name>UiState>
  <Name>UiState.kt       immutable UI state
data/<area>/
  <Area>Repository.kt    the only way to the data: Flow and suspend functions
  <Area>...DataSource.kt network, database or preferences
domain/<area>/           optional: use cases shared by several ViewModels
```

## Rules for agents

- One ViewModel per screen. It exposes one `StateFlow<XUiState>`, made with `stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), initial)` or a private `MutableStateFlow` behind `asStateFlow()`.
- `XUiState` is immutable: a data class, or a sealed interface for loading, content and error. Only the ViewModel creates new states.
- Events go up as plain functions (`onRefresh()`, `onItemClick(id)`). The ViewModel handles each one and updates the state.
- Do not send events from the ViewModel to the UI. A one-off result (navigate, show a message) is part of the state, and the UI clears it after acting. If the project already uses a Channel or SharedFlow for this, keep that in those screens.
- Collect state with `collectAsStateWithLifecycle()`. The route composable takes the ViewModel; the content composable takes only state and lambdas, so previews and tests work.
- ViewModels call repositories or use cases, never Retrofit, Ktor, OkHttp, Room or DataStore directly. Repositories expose `Flow` and `suspend` functions.
- No Android framework types in ViewModels (Context, Activity, View, Resources). Extend `ViewModel`, not `AndroidViewModel`.
- Run work in `viewModelScope` with coroutines and Flow. Inject dispatchers so tests can replace them.
- Use constructor injection with the project's DI (Hilt: `@HiltViewModel` and `@Inject constructor`).
- Add use cases only when logic is shared or complex. Do not add a domain layer for a single call.
- Test every new ViewModel: success, loading, empty and error states, with fakes for repositories and the project's flow testing tool (Turbine or similar).
- Screens built with XML or Fragments stay that way unless the task asks to migrate them.

## How the scan recognizes it

- ViewModels that expose StateFlow (or Compose state) and have no single intent entry point.
- ViewModels that use LiveData count here too, as the older form of this pattern.
