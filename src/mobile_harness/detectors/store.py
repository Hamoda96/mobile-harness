"""Store impact: changes that can block a store review or change what users must accept.

New permissions, exported components, SDK levels, privacy manifests, entitlements,
cleartext traffic and new dependencies.
"""

from __future__ import annotations

import re

from .base import DiffContext, FileChange, Finding, Severity

NAME = "store-impact"

PERMISSION = re.compile(r"<uses-permission(?:-sdk-\d+)?\s+[^>]*android:name=\"([^\"]+)\"")
EXPORTED = re.compile(r"android:exported=\"true\"")
CLEARTEXT = re.compile(r"usesCleartextTraffic=\"true\"|cleartextTrafficPermitted=\"true\"")
DEBUGGABLE = re.compile(r"android:debuggable=\"true\"")
SDK_LEVEL = re.compile(r"\b(minSdk|targetSdk|compileSdk)(?:Version)?\b\s*[=(:]?\s*(\d+)")
GRADLE_DEP = re.compile(
    r"^\s*(implementation|api|ksp|kapt|annotationProcessor|compileOnly|runtimeOnly|"
    r"debugImplementation|releaseImplementation)\s*[( ]\s*[\"']?([^\"')]+)"
)
CATALOG_LIBRARY = re.compile(r"^\s*([\w.-]+)\s*=\s*\{?\s*(?:module|group)\s*=\s*\"([^\"]+)\"")
PLIST_USAGE = re.compile(r"<key>(NS\w+UsageDescription)</key>")
ATS = re.compile(r"NSAllowsArbitraryLoads|NSExceptionAllowsInsecureHTTPLoads")
JSON_DEP = re.compile(r"^\s*\"(@?[\w./-]+)\"\s*:\s*\"[~^]?[\w.*-]+\"")
# The lowest iOS version: Xcode build settings, Swift packages and CocoaPods.
IOS_MINIMUM = re.compile(
    r"IPHONEOS_DEPLOYMENT_TARGET\s*=\s*\"?([\d.]+)|\.iOS\(\s*\.v(\d+(?:_\d+)?)|"
    r"\.iOS\(\s*\"([\d.]+)\"|platform\s+:ios\s*,\s*['\"]([\d.]+)"
)


def _finding(
    change: FileChange,
    severity: Severity,
    message: str,
    line: int | None = None,
    *,
    escalate: bool = True,
    hint: str = "",
) -> Finding:
    return Finding(NAME, severity, change.path, message, line=line, hint=hint, escalate=escalate)


def _manifest(change: FileChange) -> list[Finding]:
    found = []
    for number, text in change.added:
        if match := PERMISSION.search(text):
            found.append(
                _finding(
                    change,
                    Severity.WARNING,
                    f"New permission: {match.group(1)}.",
                    number,
                    hint="Users and store reviewers will see it.",
                )
            )
        if EXPORTED.search(text):
            found.append(
                _finding(
                    change,
                    Severity.WARNING,
                    "A component is exported: other apps can start it.",
                    number,
                )
            )
        if CLEARTEXT.search(text):
            found.append(
                _finding(change, Severity.CRITICAL, "Cleartext (http) traffic allowed.", number)
            )
        if DEBUGGABLE.search(text):
            found.append(
                _finding(change, Severity.CRITICAL, "The app is marked debuggable.", number)
            )
    return found


def _gradle(change: FileChange) -> list[Finding]:
    found = []
    removed_levels = {
        m.group(1): m.group(2) for _, t in change.removed if (m := SDK_LEVEL.search(t))
    }
    for number, text in change.added:
        if match := SDK_LEVEL.search(text):
            key, value = match.group(1), match.group(2)
            before = removed_levels.get(key)
            message = f"{key} changed" + (
                f" from {before} to {value}." if before else f" to {value}."
            )
            found.append(
                _finding(
                    change,
                    Severity.WARNING,
                    message,
                    number,
                    hint="This changes which devices and store rules apply.",
                )
            )
        if match := GRADLE_DEP.search(text):
            found.append(
                _finding(
                    change,
                    Severity.WARNING,
                    f"New dependency: {match.group(2).strip()}.",
                    number,
                    hint="Check its license, size and whether the project "
                    "already has a library for this.",
                )
            )
    return found


def _catalog(change: FileChange) -> list[Finding]:
    removed = {m.group(1) for _, t in change.removed if (m := CATALOG_LIBRARY.search(t))}
    found = []
    for number, text in change.added:
        match = CATALOG_LIBRARY.search(text)
        if match and match.group(1) not in removed:
            found.append(
                _finding(
                    change,
                    Severity.WARNING,
                    f"New library in the version catalog: {match.group(2)}.",
                    number,
                )
            )
    return found


def _plist(change: FileChange) -> list[Finding]:
    found = []
    for number, text in change.added:
        if match := PLIST_USAGE.search(text):
            found.append(
                _finding(
                    change,
                    Severity.WARNING,
                    f"New iOS permission prompt: {match.group(1)}.",
                    number,
                )
            )
        if ATS.search(text):
            found.append(
                _finding(
                    change,
                    Severity.CRITICAL,
                    "App Transport Security is weakened (insecure HTTP).",
                    number,
                )
            )
    return found


def _json_deps(change: FileChange) -> list[Finding]:
    removed = {m.group(1) for _, t in change.removed if (m := JSON_DEP.search(t))}
    in_deps = False
    found = []
    text = change.new_text or ""
    added_numbers = {number for number, _ in change.added}
    for number, line in enumerate(text.splitlines(), start=1):
        if re.search(r"\"(dependencies|devDependencies|peerDependencies)\"\s*:", line):
            in_deps = True
            continue
        if in_deps and line.strip().startswith("}"):
            in_deps = False
        match = JSON_DEP.search(line)
        if in_deps and match and number in added_numbers and match.group(1) not in removed:
            found.append(
                _finding(change, Severity.WARNING, f"New dependency: {match.group(1)}.", number)
            )
    return found


def _ios_minimum(change: FileChange) -> list[Finding]:
    def version(match: re.Match[str]) -> str:
        return next(g for g in match.groups() if g).replace("_", ".")

    before = {version(m) for _, t in change.removed if (m := IOS_MINIMUM.search(t))}
    found = []
    for number, text in change.added:
        if (match := IOS_MINIMUM.search(text)) and version(match) not in before:
            was = f" from {', '.join(sorted(before))}" if before else ""
            found.append(
                _finding(
                    change,
                    Severity.WARNING,
                    f"The minimum iOS version changed{was} to {version(match)}.",
                    number,
                    hint="Users on older iOS versions stop getting updates.",
                )
            )
    return found[:1]


def detect(ctx: DiffContext) -> list[Finding]:
    findings: list[Finding] = []
    for change in ctx.changes:
        name, path = change.name, change.path
        if change.status == "D":
            continue
        if name in ("project.pbxproj", "Package.swift", "Podfile", "project.yml"):
            findings += _ios_minimum(change)
        if name == "AndroidManifest.xml":
            findings += _manifest(change)
        elif name in ("build.gradle", "build.gradle.kts"):
            findings += _gradle(change)
        elif path.endswith("libs.versions.toml"):
            findings += _catalog(change)
        elif name == "Info.plist":
            findings += _plist(change)
        elif name == "PrivacyInfo.xcprivacy":
            findings.append(
                _finding(
                    change,
                    Severity.WARNING,
                    "The privacy manifest changed: App Store privacy details may need an update.",
                )
            )
        elif change.suffix == ".entitlements":
            findings.append(
                _finding(
                    change,
                    Severity.WARNING,
                    "Entitlements changed: capabilities and provisioning "
                    "profiles may need an update.",
                )
            )
        elif name == "package.json":
            findings += _json_deps(change)
        elif name in ("pubspec.yaml", "Podfile", "Package.swift") and change.added:
            findings.append(
                _finding(
                    change, Severity.WARNING, f"Dependencies changed in {name}.", change.added[0][0]
                )
            )
        elif name in ("app.json", "app.config.js", "app.config.ts") and re.search(
            r"permissions|infoPlist|entitlements|UsageDescription", change.added_text()
        ):
            findings.append(
                _finding(
                    change,
                    Severity.WARNING,
                    "Expo permissions or native settings changed.",
                    change.added[0][0],
                )
            )
    return findings
