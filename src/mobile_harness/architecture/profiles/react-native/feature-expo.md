+++
id = "feature-expo"
platform = "react-native"
name = "Feature folders with Expo Router"
summary = "Feature folders, Expo Router routes, TanStack Query for server data and Zustand for local state, in strict TypeScript."
fits = "New React Native apps. React Native recommends starting with a framework such as Expo."
recommended = true
order = 1
sources = [
  "https://reactnative.dev/blog/2024/06/25/use-a-framework-to-build-react-native-apps",
  "https://starter.obytes.com/getting-started/project-structure/",
]
checked = "2026-12-12"
+++

## Folders

As in the Obytes starter:

```text
src/
  app/                  Expo Router routes and layouts: thin, they render feature screens
  features/<feature>/   <feature>-screen.tsx, components/, api.ts (queries), use-<feature>-store.ts
  components/ui/        design system primitives
  lib/                  API client, auth, storage, i18n, hooks
  translations/         one file per language
```

## Rules for agents

- Route files in `app/` stay thin: they import and render a screen from `features/`.
- Server data goes through TanStack Query hooks in the feature's `api.ts`. No fetching in `useEffect`.
- Local state goes in small Zustand stores per feature. Server data does not go in a store.
- TypeScript is strict: no `any`, and API responses are typed (validated at the edge if the project uses zod or similar).
- Use the design system in `components/ui`. No inline colors or sizes that bypass the theme.
- User-facing text goes through the project's i18n with every language. Use start and end styles, never left and right.
- Expo config changes go in `app.json` or `app.config.*` and config plugins. With continuous native generation, never edit `ios/` or `android/` by hand.
- Native modules come only from Expo or libraries the project already uses. Ask before adding one.
- Navigate with Expo Router (`router.push`, typed routes if enabled). No React Navigation code in new Expo Router screens.
- Test logic and components with Jest and React Native Testing Library, as the project does.
- If the project is not feature-based, follow its existing layout.

## How the scan recognizes it

- Zustand stores or TanStack Query hooks, usually with `expo-router` and `src/features` folders.
