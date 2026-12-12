+++
id = "redux-toolkit"
platform = "react-native"
name = "Redux Toolkit and RTK Query"
summary = "A central Redux store built from Redux Toolkit slices, with RTK Query for server data."
fits = "Big teams, or apps that already run on Redux."
recommended = false
order = 2
sources = [
  "https://redux.js.org/style-guide",
  "https://redux.js.org/usage/usage-with-typescript",
]
checked = "2026-12-12"
+++

## Folders

```text
src/
  app/store.ts, app/hooks.ts   configureStore and the typed hooks
  features/<feature>/          <feature>Slice.ts, selectors, components, screens
  services/api.ts              RTK Query createApi and its endpoints
```

## Rules for agents

- State changes go through `createSlice` reducers. No hand-written action types or switch reducers in new code.
- Server data uses RTK Query endpoints (`createApi`, injected endpoints), unless the project does it another way.
- Use the typed hooks (`useAppSelector`, `useAppDispatch`), never plain `useSelector` in new code.
- Derived data uses memoized selectors (`createSelector`). Components select the smallest state they need.
- Keep values that cannot be serialized (functions, class instances, navigation objects) out of the store.
- Side effects live in RTK Query, thunks or listener middleware, never in reducers.
- One slice per feature. Slices do not import each other's internals.
- TypeScript is strict: no `any`.
- User-facing text goes through the project's i18n with every language. Use start and end styles, never left and right.
- Test reducers and selectors as plain functions, and components with React Native Testing Library.
- Navigate with the project's library (Expo Router or React Navigation).

## How the scan recognizes it

- `createSlice` or `createApi` calls.
