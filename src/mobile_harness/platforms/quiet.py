"""Telemetry opt-outs for the mobile tools that the harness and its agents run.

Every agent run and every check gets these variables, so a tool never reports usage
from this machine. Each one is documented by its tool (see docs/safety.md).
"""

from __future__ import annotations

# flutter, and dart (package:unified_analytics). Flutter reports analytics on CI machines
# when an AI agent runs it, so both are set.
FLUTTER = {"FLUTTER_SUPPRESS_ANALYTICS": "true", "DASH__SUPPRESS_ANALYTICS": "true"}
# Expo CLI (EXPO_NO_TELEMETRY) and Yarn 2+ (the enableTelemetry setting, on by default).
# The React Native CLI, npm, TypeScript, ESLint, Prettier and Jest send none.
JAVASCRIPT = {"EXPO_NO_TELEMETRY": "1", "YARN_ENABLE_TELEMETRY": "0"}

# Maestro: analytics (any value turns them off) and the new-version check.
MAESTRO = {"MAESTRO_CLI_NO_ANALYTICS": "1", "MAESTRO_DISABLE_UPDATE_CHECK": "true"}

ENV: dict[str, str] = {**FLUTTER, **JAVASCRIPT, **MAESTRO}
