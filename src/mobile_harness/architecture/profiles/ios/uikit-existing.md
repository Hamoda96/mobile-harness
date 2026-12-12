+++
id = "uikit-existing"
platform = "ios"
name = "Existing UIKit app"
summary = "An existing UIKit app (MVC, MVVM with coordinators, or VIPER). New code follows the pattern of the screens around it."
fits = "Older apps. mobile-harness never converts them on its own."
recommended = false
order = 4
sources = [
  "https://developer.apple.com/documentation/uikit",
]
checked = "2026-12-12"
+++

## Folders

Keep the project's layout. A typical one:

```text
Scenes/<Name>/   <Name>ViewController.swift, and <Name>ViewModel.swift or Presenter, Interactor, Router
Coordinators/    navigation
Services/        API and persistence
```

## Rules for agents

- Follow the pattern of the nearest existing screens: MVC, MVVM with coordinators, or VIPER.
- Navigation goes through the project's coordinators or routers. View controllers do not push each other directly when the project has coordinators.
- Keep view controllers thin. Logic goes in the view model or presenter.
- Build layout the way the project does (Auto Layout in code, storyboards or XIBs). Do not mix styles within a screen.
- Add SwiftUI screens only when the task asks, hosted in a `UIHostingController`.
- Avoid retain cycles: `[weak self]` in escaping closures, and `weak` delegates.
- Update the UI on the main thread (`@MainActor` or the project's way).
- User-facing text goes in Localizable.strings or the String Catalog with every language. Use leading and trailing anchors, never left and right.
- Test view models and presenters with fakes, as the project does.
- Do not convert screens to SwiftUI or to another pattern unless the task asks.

## How the scan recognizes it

- `UIViewController` subclasses.
