"""Stack lock: warns when a change brings in a second library for a job the project
already does with another one (two DI frameworks, two image loaders, ...)."""

from __future__ import annotations

import re

from .base import DiffContext, Finding, Severity

NAME = "stack-lock"

# job -> {library name: pattern in build files or imports}
GROUPS: dict[str, dict[str, str]] = {
    "dependency injection": {
        "Hilt": r"dagger\.hilt|hilt-android|com\.google\.dagger:hilt",
        "Koin": r"io\.insert-koin|org\.koin",
        "Dagger": r"com\.google\.dagger:dagger\b",
    },
    "networking": {
        "Retrofit": r"com\.squareup\.retrofit2|retrofit2\.",
        "Ktor client": r"io\.ktor:ktor-client|io\.ktor\.client",
        "Volley": r"com\.android\.volley",
    },
    "JSON": {
        "kotlinx.serialization": r"kotlinx-serialization-json|kotlinx\.serialization\.json",
        "Moshi": r"com\.squareup\.moshi",
        "Gson": r"com\.google\.code\.gson|com\.google\.gson",
        "Jackson": r"com\.fasterxml\.jackson",
    },
    "image loading": {
        "Coil": r"io\.coil-kt|coil3?\.",
        "Glide": r"com\.github\.bumptech\.glide",
        "Picasso": r"com\.squareup\.picasso",
        "Fresco": r"com\.facebook\.fresco",
    },
    "async": {
        "Coroutines": r"kotlinx-coroutines|kotlinx\.coroutines",
        "RxJava": r"io\.reactivex",
    },
    "local database": {
        "Room": r"androidx\.room",
        "SQLDelight": r"app\.cash\.sqldelight|com\.squareup\.sqldelight",
        "Realm": r"io\.realm",
        "ObjectBox": r"io\.objectbox",
    },
    "state management (Flutter)": {
        "Bloc": r"flutter_bloc|\bbloc:",
        "Riverpod": r"flutter_riverpod|hooks_riverpod|riverpod:",
        "Provider": r"^\s*provider:",
        "GetX": r"^\s*get:",
    },
    "state management (React Native)": {
        "Redux": r"\"@reduxjs/toolkit\"|\"redux\"",
        "Zustand": r"\"zustand\"",
        "MobX": r"\"mobx\"",
        "Jotai": r"\"jotai\"",
    },
}
BUILD_FILES = re.compile(
    r"(build\.gradle(\.kts)?|libs\.versions\.toml|pubspec\.yaml|package\.json|Podfile|"
    r"Package\.swift)$"
)


def detect(ctx: DiffContext) -> list[Finding]:
    build_changes = [c for c in ctx.changes if BUILD_FILES.search(c.path) and c.added]
    if not build_changes:
        return []
    base_text = "\n".join(
        text for path in ctx.base_files if BUILD_FILES.search(path) if (text := ctx.base_text(path))
    )
    findings: list[Finding] = []
    for job, libraries in GROUPS.items():
        present = {
            name for name, pattern in libraries.items() if re.search(pattern, base_text, re.M)
        }
        if not present:
            continue
        for change in build_changes:
            for number, text in change.added:
                for name, pattern in libraries.items():
                    if name not in present and re.search(pattern, text, re.M):
                        findings.append(
                            Finding(
                                NAME,
                                Severity.WARNING,
                                change.path,
                                f"Adds {name} for {job}, but the project already uses "
                                f"{', '.join(sorted(present))}.",
                                line=number,
                                hint="Use the existing library unless the user decided to switch.",
                                escalate=True,
                            )
                        )
    return findings
