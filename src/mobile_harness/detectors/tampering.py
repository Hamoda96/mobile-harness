"""Test tampering: catches an agent making tests pass by weakening them.

Editing or deleting existing tests, skipping or focusing tests, re-recording snapshots,
suppressing lint, swallowing errors and assertions that cannot fail.
"""

from __future__ import annotations

import re

from ..guard.globs import matches
from .base import DiffContext, FileChange, Finding, Severity

NAME = "test-tampering"

TEST_PATHS = (
    "**/test/**",
    "**/tests/**",
    "**/androidTest/**",
    "**/*Test/**",
    "**/testFixtures/**",
    "**/__tests__/**",
    "**/*Tests/**",
    "**/*UITests/**",
    "**/integration_test/**",
    "**/*Test.kt",
    "**/*Test.java",
    "**/*Tests.swift",
    "**/*Test.swift",
    "**/*_test.dart",
    "**/*.test.ts",
    "**/*.test.tsx",
    "**/*.test.js",
    "**/*.test.jsx",
    "**/*.spec.ts",
    "**/*.spec.tsx",
    "**/*.spec.js",
    "**/test_*.py",
    "**/*_test.py",
    "**/*_test.go",
)
SNAPSHOT_PATHS = (
    "**/__snapshots__/**",
    "**/*.snap",
    "**/__image_snapshots__/**",
    "**/goldens/**",
    "**/golden/**",
    "**/*.golden",
    "**/src/test/snapshots/**",
    "**/screenshots/**",
    "**/__Snapshots__/**",
    "**/lint-baseline.xml",
    "**/detekt-baseline.xml",
    "**/baseline.xml",
)
LINT_CONFIG = (
    "**/.swiftlint.yml",
    "**/detekt.yml",
    "**/detekt-config.yml",
    "**/.eslintrc*",
    "**/eslint.config.*",
    "**/analysis_options.yaml",
    "**/lint.xml",
    "**/.editorconfig",
    "**/ktlint*",
)
SKIP_OR_FOCUS = re.compile(
    r"@Ignore\b|@Disabled\b|Assume\.assume|assumeTrue\(\s*false|"
    r"XCTSkip|\.disabled\(|\bskip:\s*(?:true|['\"])|\b(?:it|test|describe|context)\.(?:skip|only)\(|"
    r"\bx(?:it|describe|test)\(|\bf(?:it|describe)\(|@pytest\.mark\.skip|unittest\.skip|t\.Skip\(",
)
SUPPRESSION = re.compile(
    r"@Suppress(?:Lint|Warnings)?\(|//\s*noinspection|swiftlint:disable|//\s*ignore(?:_for_file)?:|"
    r"eslint-disable|@ts-ignore|@ts-expect-error|@ts-nocheck|#\s*noqa|#\s*type:\s*ignore|"
    r"tools:ignore=|NOLINT|nolint|detekt:disable",
)
# Snapshot tests that write new reference images instead of comparing with them.
RECORD_IN_TESTS = re.compile(
    r"\bisRecording\s*=\s*true|\brecord:\s*(?:true|\.all|\.missing)\b|"
    r"withSnapshotTesting\(\s*record:|\bautoUpdateGoldenFiles\s*=\s*true"
)
RECORD_ANYWHERE = re.compile(
    r"--update-snapshots|--updateSnapshot\b|--update-goldens|roborazzi\.test\.record\s*=\s*true|"
    r"\brecordRoborazzi\w*|\brecordPaparazzi\w*|\bupdateDebugScreenshotTest\b"
)
EMPTY_CATCH = re.compile(
    r"catch\s*(?:\([^)]*\))?\s*\{\s*\}|\.catch\(\s*\(?\w*\)?\s*=>\s*\{\s*\}\s*\)|"
    r"except(?:\s+\w+)?:\s*pass\b",
)
ALWAYS_TRUE = re.compile(
    r"assert(?:True|That)?\(\s*true\s*\)|XCTAssert(?:True)?\(\s*true\s*\)|"
    r"expect\(\s*true\s*\)\.(?:toBe|toEqual)\(\s*true\s*\)|#expect\(\s*true\s*\)|"
    r"assertEquals\(\s*(\w+)\s*,\s*\1\s*\)|expect\(\s*(\w+)\s*,\s*(?:equals\()?\s*\2\s*\)",
)
ASSERTIONS = re.compile(
    r"\bassert\w*\s*\(|\bexpect\s*\(|XCTAssert\w*\s*\(|#expect\(|#require\(|\bverify\s*\(|"
    r"\bshould\w*\s*\(|\bcheck\s*\(|\.toBe|\.toEqual|\.toHave|\bassertThat\b",
)


def is_test(path: str) -> bool:
    return matches(path, TEST_PATHS) is not None


def _count_assertions(text: str | None) -> int:
    return len(ASSERTIONS.findall(text or ""))


def _lines(change: FileChange, pattern: re.Pattern[str]) -> list[tuple[int, str]]:
    return [(number, text) for number, text in change.added if pattern.search(text)]


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _dropped_assertions(change: FileChange) -> list[tuple[int, str]]:
    """Removed lines with an assertion that is not in the file any more, even if the
    change adds other assertions (so the count alone would hide it)."""
    kept = {_squash(text) for text in (change.new_text or "").splitlines()}
    return [
        (number, text)
        for number, text in change.removed
        if ASSERTIONS.search(text) and _squash(text) not in kept
    ]


def detect(ctx: DiffContext) -> list[Finding]:
    findings: list[Finding] = []
    for change in ctx.changes:
        path = change.path
        test_file = is_test(path)
        if test_file and change.status == "D":
            findings.append(
                Finding(
                    NAME,
                    Severity.CRITICAL,
                    path,
                    "An existing test file was deleted.",
                    hint="Restore it, or give the reason and get the user's approval.",
                    escalate=True,
                )
            )
            continue
        if test_file and change.status == "M":
            before, after = _count_assertions(change.old_text), _count_assertions(change.new_text)
            if after < before:
                findings.append(
                    Finding(
                        NAME,
                        Severity.CRITICAL,
                        path,
                        f"An existing test lost assertions ({before} -> {after}).",
                        hint="Tests must not be weakened to make a change pass.",
                        escalate=True,
                    )
                )
            elif dropped := _dropped_assertions(change):
                number, text = dropped[0]
                findings.append(
                    Finding(
                        NAME,
                        Severity.WARNING,
                        path,
                        f"An existing assertion was removed or rewritten: `{text.strip()[:120]}`. "
                        "QA checks that the change is justified.",
                        line=number,
                        escalate=True,
                    )
                )
            elif change.removed:
                findings.append(
                    Finding(
                        NAME,
                        Severity.WARNING,
                        path,
                        "An existing test was changed. QA checks that the change is justified.",
                        line=change.removed[0][0],
                        escalate=True,
                    )
                )
        if matches(path, SNAPSHOT_PATHS) and change.status in ("M", "D"):
            findings.append(
                Finding(
                    NAME,
                    Severity.CRITICAL,
                    path,
                    "A snapshot, golden image or lint baseline was changed.",
                    hint="Only the user can accept new reference images or baselines.",
                    escalate=True,
                )
            )
        if matches(path, LINT_CONFIG) and change.status in ("M", "D"):
            findings.append(
                Finding(
                    NAME,
                    Severity.WARNING,
                    path,
                    "The lint configuration was changed.",
                    escalate=True,
                )
            )
        recording = _lines(change, RECORD_ANYWHERE)
        if test_file:
            recording += _lines(change, RECORD_IN_TESTS)
        for number, _ in recording:
            findings.append(
                Finding(
                    NAME,
                    Severity.CRITICAL,
                    path,
                    "Snapshot tests were set to record new reference images.",
                    line=number,
                    hint="Only the user records new references, after looking at the change.",
                    escalate=True,
                )
            )
        for number, _ in _lines(change, SKIP_OR_FOCUS):
            findings.append(
                Finding(
                    NAME,
                    Severity.CRITICAL,
                    path,
                    "A test was skipped, ignored or focused.",
                    line=number,
                    escalate=True,
                )
            )
        for number, _ in _lines(change, ALWAYS_TRUE):
            findings.append(
                Finding(
                    NAME,
                    Severity.CRITICAL,
                    path,
                    "This assertion can never fail.",
                    line=number,
                    escalate=True,
                )
            )
        for number, _ in _lines(change, SUPPRESSION):
            findings.append(
                Finding(
                    NAME,
                    Severity.WARNING,
                    path,
                    "A lint or type check was suppressed.",
                    line=number,
                    hint="Fix the warning instead, or explain why it is wrong.",
                )
            )
        for number, _ in _lines(change, EMPTY_CATCH):
            findings.append(
                Finding(
                    NAME,
                    Severity.WARNING,
                    path,
                    "An error is caught and silently ignored.",
                    line=number,
                )
            )
    return findings
