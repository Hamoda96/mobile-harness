# Third-party notices

mobile-harness is released under the MIT License (see `LICENSE`).

## Code adapted from other projects

Only the eval fixture apps in `evals/fixtures/` start from other projects' templates:

- `evals/fixtures/rn-notes/`: made with `npx @react-native-community/cli init` from the
  React Native 0.89 template. Copyright (c) Meta Platforms, Inc. and affiliates. MIT
  License.
- `evals/fixtures/flutter-todo/`: made with `flutter create` (Flutter 3.50.3). Copyright
  2014 The Flutter Authors. BSD 3-Clause License.
- `evals/fixtures/android-shopping/`: the Gradle wrapper (`gradlew`, `gradlew.bat`,
  `gradle/wrapper/`) and the dependency versions come from Google's
  android/architecture-templates. Copyright The Android Open Source Project and Gradle,
  Inc. Apache License 2.0.

The app code in the fixtures (notes, to-do and shopping logic, screens, tests and
translations) was written for mobile-harness and is MIT like the rest.

## Ideas and prior art

These projects shaped the design. No code was copied from them unless listed above.

- **android-agent-harness** (MIT) by Rabee Elkholy: zero-token gates on changed code,
  impacted tests, EN/AR string parity, phone QA profiles.
- **agent-conductor** (MIT): a single lead with role-based agents and resumable state.
- **GitHub Spec Kit** (MIT): consistency checks between the request, the plan and the acceptance criteria.
- **BMAD Method**: PASS / CONCERNS / FAIL / WAIVED quality gates.
- **superpowers** (MIT): systematic, root-cause-first debugging.

## Tools that mobile-harness can install for you

mobile-harness does not bundle these tools. With your consent, it installs them from
their official sources, pinned to exact versions, under their own licenses. See
`src/mobile_harness/skills/catalog.py` (agent skills) and `src/mobile_harness/mcp/catalog.py`
(MCP servers) for the full lists, sources, pinned versions and licenses.
