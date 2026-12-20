# Architecture profiles

New code should look like it belongs in your app. mobile-harness reads how the project is
built, asks you once which architecture new code follows, and gives every agent the same
short rules. Code that already exists keeps its own style: agents do not refactor it unless
the task asks.

## The profiles

Each platform has a few profiles. One is recommended for new projects, based on the
platform's official guidance.

| Platform | Profiles |
|---|---|
| Android | **MVVM with unidirectional data flow** (recommended), MVI-flavored MVVM |
| Kotlin Multiplatform | **Shared UI with Compose Multiplatform** (recommended), shared logic with native UI, shared data and domain only |
| iOS | **MVVM with `@Observable`** (recommended), Model-View without view models, The Composable Architecture, existing UIKit app |
| Flutter | **MVVM, Flutter's official guide** (recommended), Bloc and Cubit, Riverpod feature-first |
| React Native | **Feature folders with Expo Router** (recommended), Redux Toolkit with RTK Query, Ignite |

You can also choose **the project's own pattern**. Then there is no profile: agents follow
the nearest existing screens.

A profile is a short Markdown file in
[`src/mobile_harness/architecture/profiles/`](../src/mobile_harness/architecture/profiles/).
It has three parts:

- **Folders**: where the files of a new feature go.
- **Rules for agents**: 10 to 12 one-line rules. These are what the team is told.
- **How the scan recognizes it**: the signs the detector looks for.

Its header lists the official pages and well-known guides it is based on, and the date
they were last checked. To read one in full:

```bash
mobile-harness architecture list
mobile-harness architecture profile android/mvi
```

## What the scan finds

`mobile-harness setup project` and `mobile-harness scan` count the screens, ViewModels or
state classes of each platform and match them to the profiles.

| Platform | What is counted |
|---|---|
| Android | ViewModel classes. An `onIntent()`-style entry, a sealed Intent or Action, or an MVI library makes it MVI; otherwise MVVM. |
| Kotlin Multiplatform | `commonMain`: shared Compose code, shared ViewModels, or data only. |
| iOS | TCA reducers, `@Observable` or `ObservableObject` view models, view controllers, and views that read models from the environment. |
| Flutter | Blocs and Cubits, Riverpod providers and notifiers, `ChangeNotifier` view models. GetX and MobX are found but have no profile. |
| React Native | Ignite, Redux Toolkit slices, Zustand and TanStack Query. MobX-State-Tree and Jotai are found but have no profile. |

The result is one of five states:

| State | Meaning | What setup asks |
|---|---|---|
| Clean | One pattern covers at least 80% of the code. | "New code follows *it*, like the existing code. OK?" |
| Mixed | Two or more patterns. | Which one new code follows. Old code keeps its own style either way. |
| Other | Mostly a pattern with no profile, for example GetX. | Keep the project's own pattern, or pick a profile. |
| New | Almost no code yet. | Which profile, with the recommended one first. |
| Unclear | Plenty of code, but no known pattern. | Keep the project's own pattern, or pick a profile. |

The scan also writes notes that help agents avoid the old mistakes, for example:

- ViewModels or UI files that call a network or database library directly.
- LiveData in older Android ViewModels, `ObservableObject` in older iOS view models.
- Files over 1,000 lines, and how many tests cover the ViewModels.
- The iOS deployment target. Below iOS 17, new view models use `ObservableObject`, because
  `@Observable` needs iOS 17.
- The Swift bridges of a Kotlin Multiplatform project (SKIE, KMP-NativeCoroutines,
  KMP-ObservableViewModel).

For Kotlin Multiplatform with shared UI or shared logic, the shared Kotlin code decides the
architecture, so setup does not ask about iOS separately.

## Changing the choice

Run `mobile-harness setup project` again, or set it directly:

```bash
mobile-harness config set architecture.android mvi
mobile-harness config set architecture.ios existing     # the project's own pattern
```

The choice is saved in `.mobile-harness/project.toml`:

```toml
[architecture]
android = "mvi"
ios = "existing"
```

Doctor shows the choice for each platform, and warns when a platform has none.

## What the agents get

- **The Planner and the Implementer** get the rules of the chosen profile after the project
  rules. If the two conflict, your project rules win.
- **QA** gets the same rules. New code that breaks them is a finding: major when it puts
  data access or business logic in the UI layer, otherwise minor. Old code is not judged by
  them.
- **The Lead's instructions** in `AGENTS.md`, which every CLI reads, name the choice in one
  line.

The order, when instructions disagree: your words in the task, then the project rules, then
the architecture profile, then skills, then the defaults.

To see exactly what the agents are told:

```bash
mobile-harness architecture
```

## The architecture gate

Rules in a prompt can be ignored, so the most common mistakes are also checked on the
diff, for zero tokens, every time the gates run:

| Layer | What it may not import, in lines the change adds |
|---|---|
| Screens and ViewModels (files in a `ui`, `presentation`, `screens`, `views`, `widgets`, `pages` or `components` folder, or named `*ViewModel`, `*Screen`, `*View`, `*Activity`, `*Fragment`, `*ViewController`, `*Page`, `*Widget`) | Network and storage libraries: Retrofit, OkHttp, Ktor client, Room, DataStore, SQLDelight, Apollo, Realm, Firestore; Alamofire, Core Data, GRDB, `URLSession.shared`; `http`, `dio`, `sqflite`, `drift`, `hive`, `shared_preferences`, `isar`; `axios`, AsyncStorage, SQLite, MMKV, Apollo Client |
| Domain (files in a `domain` or `usecase` folder) | The UI and the platform: `android.*`, `androidx.*` (but `androidx.annotation`), the app's own `ui` and `presentation` packages; SwiftUI and UIKit; `package:flutter`; `react`, `react-native` and `expo-*` |

Only new lines are read, so code that already breaks a rule does not fail the gate:
the existing code is the baseline. Test files are skipped.

A finding is **critical** (the gate fails and the Implementer fixes it) when you picked a
profile for that platform, and a **warning** (QA and the reviewer see it) when the
project follows its own pattern. When a line is right anyway, waive it with a reason:

```bash
mobile-harness task waive architecture:app/src/main/java/app/ui/OrderViewModel.kt:12 --reason "..."
```

## The project understanding file

`mobile-harness scan` writes `.mobile-harness/understanding.md`, the summary every agent
reads first. Each fact is tagged:

- **[confirmed]**: you chose it.
- **[detected]**: read from build files or code.
- **[unsure]**: a guess. Agents check it before relying on it.

Its sections:

| Section | What it holds |
|---|---|
| Platforms | The platforms found, and why. |
| Architecture | The choice for new code, what the scan found, and its notes. |
| Android | Modules, app modules, Compose and XML screens, flavors, translations. |
| Stack | The libraries the project already chose: DI, network, images, storage, navigation, async, tests, screenshot tests, code checks. |
| Design system | The design-system module, the Compose theme, XML colors and dimensions. |
| Code generation | KSP and kapt, Apollo, SQLDelight, protobuf, Wire and OpenAPI. Generated code is never edited. |
| Database | The Room database, its version, entities, exported schemas and migrations, or SQLDelight files. |
| Conventions | The commit style, recent examples, branch prefixes, and the pull request and commit templates. |

Scan again after big changes: `mobile-harness scan`.

## The suggested commit message

mobile-harness never commits during work. When a task ends, the review pack suggests a
commit message in the project's own style, learned from the last 100 commits:

| Style found | Suggestion |
|---|---|
| Conventional Commits | `feat: add an empty state to orders`, or `feat(SR-12): ...` when tickets are used as scopes |
| Ticket first | `SR-12 Add an empty state to orders`, keeping the project's brackets or colon |
| Free text | `Add an empty state to orders` |

A ticket key is used only when your request names one with the project's prefix. If the
project puts tickets first and the request names none, the message shows where it goes, for
example `SR-<number> Add an empty state to orders`. The Lead offers this message when you
decide to commit, and you can change it.
