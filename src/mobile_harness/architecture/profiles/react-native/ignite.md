+++
id = "ignite"
platform = "react-native"
name = "Ignite boilerplate"
summary = "An app made from Infinite Red's Ignite. New code follows its folders, generators, components and theme."
fits = "Projects that started from Ignite. Ignite 11 and newer ship without a state library; older versions use MobX-State-Tree."
recommended = false
order = 3
sources = [
  "https://github.com/infinitered/ignite",
  "https://infinite.red/react-native-radio/rnr-342-ignite-11-bison-with-mark-rickert",
]
checked = "2026-12-12"
+++

## Folders

```text
app/
  components/      shared components (Screen, Text, Button and more)
  screens/         one file or folder per screen
  navigators/      navigation setup and route types
  services/api/    the API client
  models/          MobX-State-Tree stores (Ignite 10 and older)
  theme/           colors, spacing, typography
  i18n/            translations
ignite/templates/  generators for new screens, components and models
```

## Rules for agents

- New screens and components follow the templates in `ignite/templates`, so they match the existing ones.
- Use the project's Ignite components (`Screen`, `Text`, `Button`) and theme tokens (colors, spacing, typography). No hardcoded styles.
- State: if `app/models` uses MobX-State-Tree, add stores there and wrap screens with `observer`. Otherwise follow the state approach the project uses.
- API calls go through the client in `app/services/api`. Screens never call fetch directly.
- Routes and their types go in `app/navigators`, typed like the existing ones.
- User-facing text goes through `app/i18n` with every language, using the `tx` props as existing screens do.
- Use start and end styles, never left and right, for right-to-left languages.
- TypeScript is strict: no `any`.
- Test with Jest and React Native Testing Library, as the project does.
- Do not upgrade Ignite or regenerate the boilerplate as part of a task.

## How the scan recognizes it

- An `ignite/` folder at the root (Ignite's generators).
