"""A Flutter project: its Dart packages, its Flutter SDK (FVM or PATH) and its
translations (ARB files). Read from files only: nothing here runs Flutter."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from ..detect import SKIP_DIRS
from ..quiet import FLUTTER

PUBSPEC = "pubspec.yaml"
NAME = re.compile(r"^name:\s*['\"]?([A-Za-z_]\w*)['\"]?\s*(?:#.*)?$", re.M)
USES_FLUTTER = re.compile(r"^\s+sdk:\s*flutter\b|^flutter:\s*$", re.M)
WORKSPACE_MEMBER = re.compile(r"^resolution:\s*workspace\b", re.M)
# Folders of a package that never hold another package.
PACKAGE_PARTS = {
    "lib",
    "test",
    "integration_test",
    "test_driver",
    "assets",
    "fonts",
    "android",
    "ios",
    "macos",
    "windows",
    "linux",
    "web",
}
MAX_PACKAGES = 200
MAX_DEPTH = 6
QUIET = FLUTTER  # telemetry off for every Flutter and Dart command, ours and the agents'


@dataclass(frozen=True)
class Package:
    name: str
    dir: str  # from the project root, with forward slashes; "" for the root package
    flutter: bool  # depends on the Flutter SDK
    workspace_member: bool = False  # `resolution: workspace`: its packages are the root's

    def prefix(self) -> str:
        return f"{self.dir}/" if self.dir else ""

    def owns(self, path: str) -> bool:
        return not self.dir or path.startswith(self.prefix())


@dataclass
class Sdk:
    flutter: list[str]  # the command that runs flutter
    dart: list[str]  # the same SDK's dart
    label: str  # how it was found, for the report
    home: Path | None = None  # the SDK folder, when known

    def uses_batch_file(self) -> bool:
        """Windows runs .bat files through cmd.exe, which reads some characters itself."""
        return self.flutter[0].lower().endswith((".bat", ".cmd"))


@dataclass
class L10n:
    arb_dir: str  # from the project root
    template: str  # the file name of the source language's ARB file
    configured: bool  # l10n.yaml exists


@dataclass
class FlutterProject:
    root: Path
    packages: list[Package] = field(default_factory=list)

    @property
    def app(self) -> Package:
        return next((p for p in self.packages if not p.dir), self.packages[0])

    def package_for(self, path: str) -> Package | None:
        """The deepest package that holds this file."""
        found = [p for p in self.packages if p.owns(path)]
        return max(found, key=lambda p: len(p.dir)) if found else None

    def by_name(self) -> dict[str, Package]:
        return {p.name: p for p in self.packages}


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _package(root: Path, folder: Path) -> Package | None:
    text = _read(folder / PUBSPEC)
    match = NAME.search(text)
    if match is None:
        return None
    rel = folder.relative_to(root).as_posix()
    return Package(
        match.group(1),
        "" if rel == "." else rel,
        bool(USES_FLUTTER.search(text)),
        bool(WORKSPACE_MEMBER.search(text)),
    )


def packages(root: Path) -> list[Package]:
    """Every Dart package in the repository (the app, a monorepo's packages, examples)."""
    found: list[Package] = []
    stack = [(root, 0)]
    while stack and len(found) < MAX_PACKAGES:
        folder, depth = stack.pop()
        is_package = (folder / PUBSPEC).is_file()
        if is_package and (package := _package(root, folder)) is not None:
            found.append(package)
        if depth >= MAX_DEPTH:
            continue
        try:
            children = sorted(p for p in folder.iterdir() if p.is_dir())
        except OSError:
            continue
        for child in reversed(children):
            name = child.name
            if name in SKIP_DIRS or name.startswith(".") or (is_package and name in PACKAGE_PARTS):
                continue
            stack.append((child, depth + 1))
    return sorted(found, key=lambda p: p.dir)


def load(root: Path) -> FlutterProject | None:
    """The Flutter project at this root, or None when the root is not a Flutter app."""
    text = _read(root / PUBSPEC)
    if not text or not USES_FLUTTER.search(text):
        return None
    found = packages(root)
    if not any(not p.dir for p in found):
        return None
    return FlutterProject(root, found)


def package_config(root: Path, package: Package) -> Path | None:
    """The package's resolved dependencies (`flutter pub get` writes them), or None. A pub
    workspace member uses its workspace's, in a folder above it."""
    folder = root / package.dir if package.dir else root
    while True:
        candidate = folder / ".dart_tool" / "package_config.json"
        if candidate.is_file():
            return candidate
        if not package.workspace_member or folder == root or folder.parent == folder:
            return None
        folder = folder.parent


# ---- the SDK -----------------------------------------------------------------------------


def fvm_version(root: Path) -> str:
    """The Flutter version FVM pins for this project ("" when none)."""
    for name, key in ((".fvmrc", "flutter"), (".fvm/fvm_config.json", "flutterSdkVersion")):
        try:
            data = json.loads(_read(root / name) or "{}")
        except ValueError:
            continue
        if isinstance(data, dict) and isinstance(data.get(key), str):
            return data[key].strip()
    return ""


def find_sdk(root: Path) -> Sdk | None:
    """The Flutter SDK the project uses: FVM's local link, FVM itself, or flutter on PATH."""
    suffix = ".bat" if sys.platform == "win32" else ""
    local = root / ".fvm" / "flutter_sdk"
    if (local / "bin" / f"flutter{suffix}").exists():
        bin_dir = local / "bin"
        return Sdk(
            [str(bin_dir / f"flutter{suffix}")],
            [str(bin_dir / f"dart{suffix}")],
            "FVM (.fvm/flutter_sdk)",
            local,
        )
    pinned = fvm_version(root)
    fvm = shutil.which("fvm")
    if pinned and fvm:
        return Sdk([fvm, "flutter"], [fvm, "dart"], f"FVM {pinned}")
    flutter = shutil.which("flutter")
    if flutter is None:
        return None
    bin_dir = Path(os.path.realpath(flutter)).parent
    dart = bin_dir / f"dart{suffix}"
    if not dart.exists():  # a wrapper script: use the dart next to it on PATH
        dart = Path(shutil.which("dart") or "dart")
    return Sdk([flutter], [str(dart)], "flutter on PATH", bin_dir.parent)


def sdk_version(sdk: Sdk) -> str:
    """The SDK's Flutter version, from its version file ("" when it cannot be read)."""
    if sdk.home is None:
        return ""
    try:
        data = json.loads(_read(sdk.home / "bin" / "cache" / "flutter.version.json") or "{}")
    except ValueError:
        return ""
    version = data.get("frameworkVersion") if isinstance(data, dict) else None
    if isinstance(version, str) and version:
        return version
    return _read(sdk.home / "version").strip()  # older SDKs


# ---- translations ------------------------------------------------------------------------


def _yaml_value(text: str, key: str) -> str:
    match = re.search(rf"^{re.escape(key)}:\s*['\"]?([^'\"#\n]+?)['\"]?\s*(?:#.*)?$", text, re.M)
    return match.group(1).strip() if match else ""


def l10n(root: Path, package: Package | None = None) -> L10n:
    """Where the package keeps its ARB files (Flutter's gen-l10n defaults when not set)."""
    folder = root / package.dir if package and package.dir else root
    prefix = package.prefix() if package else ""
    config = folder / "l10n.yaml"
    text = _read(config) if config.is_file() else ""
    arb_dir = _yaml_value(text, "arb-dir").strip("/") or "lib/l10n"
    template = _yaml_value(text, "template-arb-file") or "app_en.arb"
    return L10n(f"{prefix}{arb_dir}", template, bool(text))


def arb_locale(name: str) -> str:
    """The locale at the end of an ARB file name: app_en.arb -> en, intl_pt_BR.arb ->
    pt_BR, app_zh_Hant_TW.arb -> zh_Hant_TW ("" when there is none)."""
    parts = re.split(r"[_-]", name.removesuffix(".arb"))
    tail: list[str] = []
    if len(parts) > 1 and re.fullmatch(r"[A-Z]{2}|\d{3}", parts[-1]):
        tail.insert(0, parts.pop())
    if len(parts) > 1 and re.fullmatch(r"[A-Z][a-z]{3}", parts[-1]):
        tail.insert(0, parts.pop())
    if parts and re.fullmatch(r"[a-z]{2,3}", parts[-1]):
        return "_".join([parts[-1], *tail])
    return ""
