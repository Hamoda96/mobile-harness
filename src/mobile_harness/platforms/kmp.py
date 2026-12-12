"""Kotlin Multiplatform: targets, source sets, the Gradle tasks that check a change, and
`expect` declarations without an `actual`.

A KMP module compiles each source set for some of its targets: commonMain for all of them,
iosMain for the iOS ones, androidMain for Android. A change is checked on the targets its
source sets reach. Android, JVM and web targets build anywhere; Apple targets only on a
Mac, so elsewhere the report says they were not compiled.
"""

from __future__ import annotations

import platform
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..detectors.base import DiffContext, Finding, Severity

APPLE = ("ios", "macos", "tvos", "watchos")
TARGET_CALL = re.compile(
    r"\b(?P<kind>androidTarget|jvm|js|wasmJs|wasmWasi|ios|iosX64|iosArm64|iosSimulatorArm64|"
    r"macosX64|macosArm64|tvosX64|tvosArm64|tvosSimulatorArm64|watchosArm32|watchosArm64|"
    r"watchosX64|watchosSimulatorArm64|watchosDeviceArm64|linuxX64|linuxArm64|mingwX64|"
    r"androidNativeArm32|androidNativeArm64|androidNativeX86|androidNativeX64)"
    r"\s*(?:\(\s*(?:\"(?P<name>\w+)\")?|\{)"
)
# The Android-KMP library plugin (AGP 8.10+): `kotlin { android { } }` or `androidLibrary { }`.
ANDROID_LIBRARY = re.compile(
    r"kotlin\.multiplatform\.library|[Kk]otlinMultiplatformLibrary|MultiplatformAndroidLibrary|"
    r"multiplatform\.android\.library|\bandroidLibrary\s*\{"
)
# How an Xcode project gets a KMP framework: the Gradle run script, CocoaPods or a path.
XCODE_USES_KOTLIN = re.compile(
    r"embedAndSignAppleFrameworkForXcode|syncFramework|xcode-frameworks|"
    r"kotlin\.native\.cocoapods|:path\s*=>\s*['\"][^'\"]*shared"
)
TEST_SUFFIXES = ("InstrumentedTest", "DeviceTest", "HostTest", "UnitTest", "Test")
DEVICE_TEST_SUFFIXES = ("InstrumentedTest", "DeviceTest")
# Source set folders that show a target when the build file does not (a convention plugin).
FOLDER_TARGETS = {
    "jvmMain": [("jvm", "jvm")],
    "desktopMain": [("desktop", "jvm")],
    "jsMain": [("js", "js")],
    "wasmJsMain": [("wasmJs", "wasmJs")],
    "iosMain": [
        ("iosArm64", "iosArm64"),
        ("iosSimulatorArm64", "iosSimulatorArm64"),
        ("iosX64", "iosX64"),
    ],
    "appleMain": [
        ("iosArm64", "iosArm64"),
        ("iosSimulatorArm64", "iosSimulatorArm64"),
        ("iosX64", "iosX64"),
    ],
    "macosMain": [("macosArm64", "macosArm64"), ("macosX64", "macosX64")],
}
MODIFIERS = (
    r"(?:(?:public|internal|private|protected|open|abstract|sealed|data|inline|value|"
    r"annotation|enum|suspend|operator|infix|external|const|inner)\s+)*"
)
DECLARATION = r"(?:fun|class|interface|object|val|var|typealias)"
EXPECT = re.compile(
    r"^[ \t]*(?:@[\w.]+(?:\([^)\n]*\))?\s+)*"
    + MODIFIERS
    + r"expect\s+"
    + MODIFIERS
    + DECLARATION
    + r"\s+(?:<[^>\n]*>\s*)?(?P<name>[\w.`]+)",
    re.M,
)


@dataclass(frozen=True)
class Target:
    name: str  # what Gradle tasks are named after: android, iosArm64, desktop...
    kind: str  # the DSL call that made it: androidTarget, android, jvm, iosArm64...

    @property
    def family(self) -> str:
        if self.kind in ("androidTarget", "android"):
            return "android"
        if self.kind.startswith(APPLE):
            return "apple"
        if self.kind in ("js", "wasmJs", "wasmWasi"):
            return "web"
        if self.native:
            return "native"
        return "jvm"

    @property
    def native(self) -> bool:
        return self.kind.startswith((*APPLE, "linux", "mingw", "androidNative"))


GROUPS: dict[str, Callable[[Target], bool]] = {
    "android": lambda t: t.family == "android",
    "apple": lambda t: t.family == "apple",
    "native": lambda t: t.native,
    "web": lambda t: t.kind in ("js", "wasmJs"),
    "wasm": lambda t: t.kind.startswith("wasm"),
    "ios": lambda t: t.kind.startswith("ios"),
    "macos": lambda t: t.kind.startswith("macos"),
    "tvos": lambda t: t.kind.startswith("tvos"),
    "watchos": lambda t: t.kind.startswith("watchos"),
    "linux": lambda t: t.kind.startswith("linux"),
    "mingw": lambda t: t.kind.startswith("mingw"),
    "androidNative": lambda t: t.kind.startswith("androidNative"),
}


def targets(build_text: str, android_library: bool = False) -> list[Target]:
    """The targets a KMP build file declares (comments already stripped)."""
    found: list[Target] = []
    for match in TARGET_CALL.finditer(build_text):
        kind = match["kind"]
        if kind == "ios":  # the old shortcut for iosX64 and iosArm64
            pairs = [("iosX64", "iosX64"), ("iosArm64", "iosArm64")]
        elif kind == "androidTarget":
            pairs = [("android", kind)]
        else:
            pairs = [(match["name"] or kind, kind)]
        _add(found, pairs)
    if android_library:
        _add(found, [("android", "android")])
    return found


def targets_from_folders(module_dir: Path, android_library: bool) -> list[Target]:
    """For a module whose targets are set in a convention plugin: guess them from its
    source set folders. A guessed task Gradle does not know is skipped, with a note."""
    found: list[Target] = []
    names = {p.name for p in (module_dir / "src").glob("*") if p.is_dir()}
    if names & {"androidMain", "androidUnitTest", "androidHostTest"}:
        _add(found, [("android", "android" if android_library else "androidTarget")])
    for folder, pairs in FOLDER_TARGETS.items():
        if folder in names:
            _add(found, pairs)
    return found


def _add(found: list[Target], pairs: list[tuple[str, str]]) -> None:
    for name, kind in pairs:
        if all(t.name != name for t in found):
            found.append(Target(name, kind))


def is_android_library(build_text: str) -> bool:
    return bool(ANDROID_LIBRARY.search(build_text))


def split_source_set(name: str) -> tuple[str, bool]:
    """'iosMain' -> ('ios', False); 'androidUnitTest' -> ('android', True)."""
    for suffix in TEST_SUFFIXES:
        if name.endswith(suffix) and len(name) > len(suffix):
            return name[: -len(suffix)], True
    if name.endswith("Main") and len(name) > 4:
        return name[:-4], False
    return name, False


def reaches(source_set: str, module_targets: list[Target]) -> list[Target]:
    """The targets a source set is compiled for. An unknown shared set reaches them all."""
    prefix, _ = split_source_set(source_set)
    if prefix == "common":
        return list(module_targets)
    exact = [t for t in module_targets if t.name == prefix]
    if exact:
        return exact
    group = GROUPS.get(prefix)
    if group is not None:
        return [t for t in module_targets if group(t)]
    return list(module_targets)


def source_set_of(module_dir: str, path: str) -> str | None:
    """'shared/src/iosMain/kotlin/A.kt' in module folder 'shared' -> 'iosMain'."""
    prefix = f"{module_dir}/src/" if module_dir else "src/"
    if not path.startswith(prefix):
        return None
    return path[len(prefix) :].split("/", 1)[0] or None


# ---- which tasks check a change ---------------------------------------------------------


@dataclass
class Host:
    mac: bool
    arm: bool

    @classmethod
    def here(cls) -> Host:
        return cls(sys.platform == "darwin", platform.machine().lower() in ("arm64", "aarch64"))


def buildable(module_targets: list[Target], host: Host) -> tuple[list[Target], list[Target]]:
    """The targets to build here, and the ones this computer does not build.

    On a Mac, one target per Apple system: the simulator (or Mac) target for this
    processor, the one Xcode and the tests use. Off a Mac, no Apple target builds.
    """
    chosen: list[Target] = []
    skipped: list[Target] = []
    for target in module_targets:
        if target.family == "native":
            skipped.append(target)  # desktop native targets: not checked
        elif target.family != "apple":
            chosen.append(target)
    for system in APPLE:
        group = [t for t in module_targets if t.kind.startswith(system)]
        if not group:
            continue
        if not host.mac:
            skipped += group
            continue
        if system == "macos":
            order = ["macosArm64", "macosX64"] if host.arm else ["macosX64", "macosArm64"]
        elif host.arm:
            order = [f"{system}SimulatorArm64", f"{system}Arm64", f"{system}X64"]
        else:
            order = [f"{system}X64", f"{system}SimulatorArm64", f"{system}Arm64"]
        chosen.append(
            min(group, key=lambda t: order.index(t.kind) if t.kind in order else len(order))
        )
    return chosen, skipped


def runs_tests(target: Target, host: Host) -> bool:
    """Tests that run without a browser or a device: JVM, Android host tests, simulators."""
    if target.family in ("android", "jvm"):
        return True
    if target.family == "apple" and host.mac:
        if target.kind.startswith("macos"):
            return target.kind == ("macosArm64" if host.arm else "macosX64")
        return "SimulatorArm64" in target.kind or target.kind.endswith("X64")
    return False


def _cap(name: str) -> str:
    return name[:1].upper() + name[1:]


def compile_task(module: str, target: Target, android_variant: str) -> str:
    if target.family == "android":
        if target.kind == "android":  # the Android-KMP library plugin
            return f"{module}:compileAndroidMain"
        return f"{module}:compile{android_variant}KotlinAndroid"
    return f"{module}:compileKotlin{_cap(target.name)}"


def test_task(module: str, target: Target, android_variant: str) -> str:
    if target.family == "android":
        if target.kind == "android":
            return f"{module}:testAndroidHostTest"
        return f"{module}:test{android_variant}UnitTest"
    return f"{module}:{target.name}Test"


@dataclass
class ModulePlan:
    compile: list[str] = field(default_factory=list)
    test: list[str] = field(default_factory=list)
    not_built: list[Target] = field(default_factory=list)  # reached, but not built here
    families: set[str] = field(default_factory=set)  # android, apple, jvm, web, native


def plan_module(
    module: str,
    module_targets: list[Target],
    source_sets: set[str] | None,
    android_variant: str,
    host: Host,
    *,
    tests: bool = True,
    families: set[str] | None = None,
) -> ModulePlan:
    """Tasks for one KMP module. `source_sets` are its changed source sets; None means
    the module only depends on the change, so it is compiled for the `families` the
    change reached (every family when None), and not tested."""
    chosen, skipped = buildable(module_targets, host)
    fast = next(
        (t for t in chosen if t.family == "jvm"),
        next((t for t in chosen if t.family == "android"), None),
    )
    reached: list[Target] = []
    tested: list[Target] = []
    for name in sorted(source_sets or []):
        if name.endswith(DEVICE_TEST_SUFFIXES):
            continue  # instrumented tests need a device
        hits = reaches(name, module_targets)
        reached += [t for t in hits if t not in reached]
        if not tests:
            continue
        if len(module_targets) > 1 and len(hits) == len(module_targets):
            picks = [fast] if fast is not None else []  # shared code: one fast host is enough
        else:
            picks = [t for t in hits if t in chosen and runs_tests(t, host)]
        tested += [t for t in picks if t not in tested]
    if source_sets is None:
        reached = [t for t in module_targets if families is None or t.family in families]
    plan = ModulePlan(families={t.family for t in reached})
    plan.compile = [compile_task(module, t, android_variant) for t in chosen if t in reached]
    plan.test = [test_task(module, t, android_variant) for t in tested]
    plan.not_built = [t for t in skipped if t in reached]
    return plan


def not_built_note(not_built: dict[str, list[Target]]) -> list[str]:
    """Plain lines for the report: which targets of which modules were not compiled here."""
    notes = []
    apple = [
        f"{m} ({', '.join(t.name for t in ts if t.family == 'apple')})"
        for m, ts in not_built.items()
        if any(t.family == "apple" for t in ts)
    ]
    if apple:
        notes.append(f"Apple targets were not compiled here, they need a Mac: {'; '.join(apple)}.")
    other = [
        f"{m} ({', '.join(t.name for t in ts if t.family != 'apple')})"
        for m, ts in not_built.items()
        if any(t.family != "apple" for t in ts)
    ]
    if other:
        notes.append(f"Native desktop targets are not checked: {'; '.join(other)}.")
    return notes


def xcode_uses_kotlin(root: Path) -> bool:
    """Whether an Xcode project here builds a KMP framework (run script, CocoaPods, path)."""
    candidates = [*root.glob("*.xcodeproj/project.pbxproj")]
    candidates += [*root.glob("*/*.xcodeproj/project.pbxproj")]
    candidates += [p for p in (root / "Podfile", *root.glob("*/Podfile")) if p.exists()]
    for path in candidates:
        try:
            if XCODE_USES_KOTLIN.search(path.read_text(encoding="utf-8", errors="replace")):
                return True
        except OSError:
            continue
    return False


# ---- expect without actual -----------------------------------------------------------------


def declared_expects(text: str) -> list[tuple[str, int]]:
    """(name, line) of each `expect` declaration."""
    found = []
    for match in EXPECT.finditer(text):
        name = match["name"].strip("`").rsplit(".", 1)[-1]
        found.append((name, text.count("\n", 0, match.start("name")) + 1))
    return found


def _actual(name: str) -> re.Pattern[str]:
    return re.compile(
        r"\bactual\s+"
        + MODIFIERS
        + DECLARATION
        + r"\s+(?:<[^>\n]*>\s*)?(?:[\w.<>?, ]+\.)?`?"
        + re.escape(name)
        + r"`?(?!\w)"
    )


def missing_actuals(
    ctx: DiffContext, modules: dict[str, tuple[Path, list[Target]]]
) -> list[Finding]:
    """A new `expect` needs an `actual` for every target its source set reaches.

    `modules` maps each KMP module's folder (relative to the repository, "" for the root)
    to its absolute folder and its targets. Off a Mac this is the only check that sees a
    missing iOS `actual`.
    """
    findings: list[Finding] = []
    texts: dict[Path, dict[str, str]] = {}
    for change in ctx.changes:
        if change.status == "D" or change.suffix != ".kt" or not change.added:
            continue
        owners = [d for d in modules if not d or change.path.startswith(f"{d}/")]
        if not owners:
            continue
        owner = max(owners, key=len)
        folder, module_targets = modules[owner]
        expect_set = source_set_of(owner, change.path)
        if not expect_set or split_source_set(expect_set)[1] or not module_targets:
            continue
        added = {number for number, _ in change.added}
        new = [(n, line) for n, line in declared_expects(change.new_text or "") if line in added]
        if not new:
            continue
        if folder not in texts:
            texts[folder] = {
                d.name: _kotlin_text(d)
                for d in sorted((folder / "src").glob("*"))
                if d.is_dir() and not split_source_set(d.name)[1]
            }
        others = {s: text for s, text in texts[folder].items() if s != expect_set}
        needed = reaches(expect_set, module_targets)
        for name, line in new:
            pattern = _actual(name)
            covered = {
                t.name
                for source_set, text in others.items()
                if pattern.search(text)
                for t in reaches(source_set, module_targets)
            }
            missing = [t.name for t in needed if t.name not in covered]
            if missing:
                findings.append(
                    Finding(
                        "kmp",
                        Severity.CRITICAL,
                        change.path,
                        f"`expect` {name} has no `actual` for: {', '.join(missing)}.",
                        line,
                        hint="Add the `actual` in each platform source set (for example "
                        f"androidMain and iosMain), or move the code out of {expect_set} if "
                        "only some platforms need it.",
                    )
                )
    return findings


def _kotlin_text(folder: Path) -> str:
    parts = []
    for path in sorted(folder.rglob("*.kt")):
        try:
            parts.append(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return "\n".join(parts)
