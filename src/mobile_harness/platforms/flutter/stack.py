"""What a Flutter project is made of, for the understanding file every agent reads."""

from __future__ import annotations

import re
from pathlib import Path

from ...sources import Sources, plural, short_list
from .project import FlutterProject, arb_locale, fvm_version, l10n

GENERATORS = (
    "freezed",
    "json_serializable",
    "riverpod_generator",
    "retrofit_generator",
    "injectable_generator",
    "auto_route_generator",
    "go_router_builder",
    "drift_dev",
    "hive_generator",
    "mockito",
    "envied_generator",
    "slang_build_runner",
)


def _pubspecs(root: Path, project: FlutterProject) -> str:
    texts = []
    for package in project.packages:
        path = root / package.dir / "pubspec.yaml" if package.dir else root / "pubspec.yaml"
        try:
            texts.append(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return "\n".join(texts)


def describe(root: Path, project: FlutterProject, sources: Sources) -> list[str]:
    lines = ["", "## Flutter"]
    flutter = "fvm flutter" if fvm_version(root) else "flutter"
    dart = "fvm dart" if fvm_version(root) else "dart"
    if len(project.packages) > 1:
        names = [f"{p.name} ({p.dir or 'root'})" for p in project.packages]
        lines.append(f"- Packages: {short_list(names, 10)} [detected]")
    if pinned := fvm_version(root):
        lines.append(
            f"- Flutter {pinned}, pinned with FVM: run Flutter as `fvm flutter` [detected]"
        )
    lines.append(
        f"- Dependencies: after changing pubspec.yaml run `{flutter} pub get`; the updated "
        "pubspec.lock is part of the change. A new package needs the user's OK [detected]"
    )
    pubspecs = _pubspecs(root, project)
    arb = sources.paths(".arb")
    if arb:
        config = l10n(root, project.app)
        locales = sorted({loc for path in arb if (loc := arb_locale(path.rsplit("/", 1)[-1]))})
        generated = config.configured or re.search(r"^\s+generate:\s*true", pubspecs, re.M)
        regenerate = f". After changing them run `{flutter} gen-l10n`" if generated else ""
        lines.append(
            f"- Translations: ARB files in {config.arb_dir} ({', '.join(locales) or 'one'}), "
            f"template {config.template}{regenerate} [detected]"
        )
    if re.search(r"^\s+build_runner:", pubspecs, re.M):
        found = [name for name in GENERATORS if re.search(rf"^\s+{name}:", pubspecs, re.M)]
        what = f" ({', '.join(found)})" if found else ""
        lines.append(
            f"- Code generation: build_runner{what}. After changing annotated code run "
            f"`{dart} run build_runner build --delete-conflicting-outputs`; never edit "
            "*.g.dart or *.freezed.dart by hand [detected]"
        )
    tests = sources.tests(".dart")
    if tests:
        goldens = sum(1 for f in tests if "matchesGoldenFile" in f.text)
        golden_note = (
            f", {goldens} with golden images: never re-record goldens (only the user does, "
            "after looking)"
            if goldens
            else ""
        )
        lines.append(f"- Tests: {plural(len(tests), 'test file')}{golden_note} [detected]")
    native = [
        name
        for name, folder in (("Android (android/)", "android"), ("iOS (ios/)", "ios"))
        if (root / folder).is_dir()
    ]
    if native:
        lines.append(
            f"- Native code: {', '.join(native)}. Checks build the app only when that code "
            "changes [detected]"
        )
    return lines
