"""Architecture gate: new imports that cross a layer the wrong way.

Only lines the change adds are read, so old code that already breaks a rule is left
alone (the existing code is the baseline). A screen or ViewModel that reaches for the
network or the database, and a domain file that pulls in the UI or the platform, are
the two mistakes that agents make most and that a reviewer misses most, so these are
the rules. Each one is a plain import check: it costs no tokens and gives the same
answer every time.

A finding is critical when the user picked a named architecture profile for that
platform (`architecture.<platform>` in the config), and a warning otherwise.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..architecture.profiles import EXISTING
from .base import DiffContext, FileChange, Finding, Severity
from .tampering import is_test

NAME = "architecture"

UI_DIRS = frozenset(
    {"ui", "presentation", "screen", "screens", "view", "views", "widgets", "pages", "components"}
)
DOMAIN_DIRS = frozenset({"domain", "usecase", "usecases"})
UI_NAMES = re.compile(
    r"(?:ViewModel|Screen|Activity|Fragment|View|ViewController|Page|Widget)\.(?:kt|java|swift)$"
)


@dataclass(frozen=True)
class Rule:
    suffixes: tuple[str, ...]
    platforms: tuple[str, ...]  # whose profile makes this rule strict
    layer: str  # "ui" or "domain"
    pattern: re.Pattern[str]
    message: str
    hint: str
    skip: re.Pattern[str] | None = None  # allowed even though the pattern matches


KOTLIN = (".kt", ".kts", ".java")
KOTLIN_DATA = re.compile(
    r"^\s*import\s+(retrofit2|okhttp3|io\.ktor\.client|androidx\.room|android\.database|"
    r"androidx\.datastore|com\.apollographql|io\.realm|app\.cash\.sqldelight|"
    r"com\.google\.firebase\.firestore)\b"
)
KOTLIN_PLATFORM = re.compile(
    r"^\s*import\s+(android\.|androidx\.|[\w.]*\.(?:ui|presentation)\.|"
    r"retrofit2|okhttp3|io\.ktor\.client|io\.realm|com\.apollographql)"
)
KOTLIN_ALLOWED = re.compile(r"^\s*import\s+androidx\.annotation\.")
SWIFT = (".swift",)
SWIFT_DATA = re.compile(
    r"^\s*import\s+(CoreData|Alamofire|RealmSwift|GRDB|Apollo|FirebaseFirestore)\b|"
    r"\bURLSession\.shared\b"
)
SWIFT_UI = re.compile(r"^\s*import\s+(SwiftUI|UIKit)\b")
DART = (".dart",)
DART_DATA = re.compile(
    r"^\s*import\s+['\"]package:(http|dio|sqflite|drift|hive|hive_flutter|"
    r"shared_preferences|cloud_firestore|isar|graphql_flutter)/"
)
DART_UI = re.compile(r"^\s*import\s+['\"]package:flutter/")
JS = (".ts", ".tsx", ".js", ".jsx")
JS_DATA = re.compile(
    r"""(?:from\s+|require\(\s*)['"](axios|@react-native-async-storage/async-storage|"""
    r"""react-native-sqlite-storage|expo-sqlite|realm|react-native-mmkv|"""
    r"""@react-native-firebase/firestore|@apollo/client)['"]"""
)
JS_UI = re.compile(r"""(?:from\s+|require\(\s*)['"](react|react-native|expo-[\w-]+)['"]""")

UI_MESSAGE = "A screen or ViewModel talks to the network or database directly ({what})."
UI_HINT = "Go through a repository or use case in the data layer, as the existing screens do."
DOMAIN_MESSAGE = "The domain layer now depends on the UI or the platform ({what})."
DOMAIN_HINT = "Keep domain code plain; put this in the data or UI layer and pass the result in."

RULES = (
    Rule(KOTLIN, ("android", "kmp"), "ui", KOTLIN_DATA, UI_MESSAGE, UI_HINT),
    Rule(
        KOTLIN,
        ("android", "kmp"),
        "domain",
        KOTLIN_PLATFORM,
        DOMAIN_MESSAGE,
        DOMAIN_HINT,
        skip=KOTLIN_ALLOWED,
    ),
    Rule(SWIFT, ("ios",), "ui", SWIFT_DATA, UI_MESSAGE, UI_HINT),
    Rule(SWIFT, ("ios",), "domain", SWIFT_UI, DOMAIN_MESSAGE, DOMAIN_HINT),
    Rule(DART, ("flutter",), "ui", DART_DATA, UI_MESSAGE, UI_HINT),
    Rule(DART, ("flutter",), "domain", DART_UI, DOMAIN_MESSAGE, DOMAIN_HINT),
    Rule(JS, ("react-native",), "ui", JS_DATA, UI_MESSAGE, UI_HINT),
    Rule(JS, ("react-native",), "domain", JS_UI, DOMAIN_MESSAGE, DOMAIN_HINT),
)


def layer(path: str) -> str | None:
    """'domain', 'ui' or None, from the folders in the path and the file name."""
    parts = [p.lower() for p in path.split("/")[:-1]]
    if DOMAIN_DIRS & set(parts):
        return "domain"
    if UI_DIRS & set(parts) or UI_NAMES.search(path.rsplit("/", 1)[-1]):
        return "ui"
    return None


def strict_platforms(picks: dict[str, str]) -> set[str]:
    """Platforms where the user picked a named profile, so a broken rule blocks."""
    return {platform for platform, value in picks.items() if value and value != EXISTING}


def _what(match: re.Match[str]) -> str:
    found = next((g for g in match.groups() if g), match.group(0))
    return found.strip().rstrip(".")


def _check(change: FileChange, where: str, strict: set[str]) -> list[Finding]:
    findings = []
    for rule in RULES:
        if rule.layer != where or change.suffix not in rule.suffixes:
            continue
        severity = Severity.CRITICAL if strict & set(rule.platforms) else Severity.WARNING
        for number, text in change.added:
            match = rule.pattern.search(text)
            if match is None or (rule.skip is not None and rule.skip.search(text)):
                continue
            findings.append(
                Finding(
                    NAME,
                    severity,
                    change.path,
                    rule.message.format(what=_what(match)),
                    line=number,
                    hint=rule.hint,
                )
            )
    return findings


def detect(ctx: DiffContext, picks: dict[str, str] | None = None) -> list[Finding]:
    strict = strict_platforms(picks or {})
    findings: list[Finding] = []
    for change in ctx.changes:
        if change.status == "D" or change.binary or is_test(change.path):
            continue
        where = layer(change.path)
        if where is not None:
            findings += _check(change, where, strict)
    return findings
