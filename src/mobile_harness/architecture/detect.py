"""Find the architecture a project already follows, for each platform, and how consistently.

Each analyzer counts units (a ViewModel, a reducer, a Bloc, a store) and labels each one
with the profile it follows. The report then says whether the project is clean (one
pattern in 80% of the units or more), mixed, on a pattern that has no profile, new, or
unclear. Nothing runs: it only reads source files.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..sources import Sources, plural, short_list
from . import profiles

CLEAN, MIXED, OTHER, NEW, UNCLEAR = "clean", "mixed", "other", "new", "unclear"
CONSISTENT = 80  # percent of the units on one pattern
SMALL_PROJECT = 30  # source files: fewer than this and no units means a new project
BIG_FILE_LINES = 1000


@dataclass
class Report:
    platform: str
    unit: str  # what was counted, in plural: "ViewModels", "state classes"
    counts: dict[str, int] = field(default_factory=dict)  # profile id -> units
    others: dict[str, int] = field(default_factory=dict)  # a pattern with no profile -> units
    examples: dict[str, list[str]] = field(default_factory=dict)  # pattern -> file names
    notes: list[str] = field(default_factory=list)
    files: int = 0  # source files read
    evidence: str = ""  # for project-level choices (KMP, Ignite): why

    def add(self, key: str, file_name: str, *, profile: bool = True, count: int = 1) -> None:
        table = self.counts if profile else self.others
        table[key] = table.get(key, 0) + count
        names = self.examples.setdefault(key, [])
        if file_name not in names and len(names) < 3:
            names.append(file_name)

    @property
    def total(self) -> int:
        return sum(self.counts.values()) + sum(self.others.values())

    def _merged(self) -> dict[str, int]:
        return {k: v for k, v in {**self.counts, **self.others}.items() if v}

    @property
    def dominant(self) -> str | None:
        merged = self._merged()
        if not merged:
            return None
        order = {p.id: p.order for p in profiles.for_platform(self.platform)}
        return max(merged, key=lambda key: (merged[key], -order.get(key, 99)))

    @property
    def consistency(self) -> int:
        dominant = self.dominant
        if dominant is None:
            return 0
        return round(100 * self._merged()[dominant] / self.total)

    @property
    def status(self) -> str:
        if not self.total:
            return NEW if self.files < SMALL_PROJECT else UNCLEAR
        consistent = self.consistency >= CONSISTENT
        if self.dominant in self.counts:
            return CLEAN if consistent else MIXED
        return OTHER if consistent else MIXED

    def label(self, key: str) -> str:
        profile = profiles.get(self.platform, key)
        return profile.name if profile else key

    def ranked(self) -> list[str]:
        """Patterns found, most used first."""
        merged = self._merged()
        dominant = self.dominant
        rest = sorted((k for k in merged if k != dominant), key=lambda k: -merged[k])
        return ([dominant] if dominant else []) + rest

    def found(self) -> str:
        """One line for people: what the scan found."""
        if self.evidence and self.dominant:
            return f"{self.label(self.dominant)} ({self.evidence})"
        if not self.total:
            return f"no {self.unit} found in {self.files} source files"
        merged = self._merged()
        first, *rest = self.ranked()
        parts = [
            f"{self.label(first)} in {merged[first]} of {self.total} {self.unit} "
            f"({self.consistency}%)"
        ]
        parts += [f"{self.label(key)} in {merged[key]}" for key in rest]
        return "; ".join(parts)


def _big_files(report: Report, files: list) -> None:
    big = sorted(((f.lines, f.name) for f in files if f.lines > BIG_FILE_LINES), reverse=True)
    if big:
        listed = short_list([f"{name} ({lines:,} lines)" for lines, name in big])
        report.notes.append(f"{plural(len(big), 'file')} over {BIG_FILE_LINES:,} lines: {listed}.")


# ---- Android ------------------------------------------------------------------------

KOTLIN_VM = re.compile(
    r"^[ \t]*(?:@[\w.]+(?:\([^)]*\))?\s+)*(?:(?:public|internal|final|open)\s+)*"
    r"class\s+\w*ViewModel\b",
    re.M,
)
MVI_SIGN = re.compile(
    r"\bfun\s+(?:on|handle|process|dispatch|send|submit|accept|post)(?:Ui)?"
    r"(?:Intent|Action|Event)s?\s*\("
    r"|\bsealed\s+(?:interface|class)\s+\w*(?:Intent|Action)\b"
    r"|\bContainerHost\s*<|\bintent\s*\{|\breduce\s*\{\s*state\b|\b\w*Mvi\w*\b"
)
LIVEDATA = re.compile(r"\b(?:Mutable)?LiveData\s*<")
STATEFLOW = re.compile(r"\b(?:Mutable)?StateFlow\s*<|\bstateIn\s*\(|\bmutableStateOf\s*\(")
ANDROID_UI = re.compile(r"@Composable\b|\bclass\s+\w+(?:Activity|Fragment)\b")
DATA_IMPORT = re.compile(
    r"^import\s+(?:retrofit2|okhttp3|io\.ktor\.client|androidx\.room|android\.database|"
    r"androidx\.datastore|com\.apollographql)\b",
    re.M,
)


def android(root: Path, sources: Sources | None = None) -> Report:
    sources = sources or Sources(root)
    main = sources.main(".kt", ".java")
    report = Report("android", "ViewModels", files=len(main))
    livedata, data_vms, data_ui = [], [], []
    for f in main:
        if KOTLIN_VM.search(f.text):
            key = "mvi" if MVI_SIGN.search(f.text) else "mvvm-udf"
            report.add(key, f.name)
            if key == "mvvm-udf" and LIVEDATA.search(f.text) and not STATEFLOW.search(f.text):
                livedata.append(f.name)
            if DATA_IMPORT.search(f.text):
                data_vms.append(f.name)
        elif ANDROID_UI.search(f.text) and DATA_IMPORT.search(f.text):
            data_ui.append(f.name)
    if livedata:
        report.notes.append(
            f"LiveData, the older form, in {plural(len(livedata), 'ViewModel')} "
            f"({short_list(livedata)}). Keep it there; new code uses StateFlow."
        )
    if data_vms:
        report.notes.append(
            f"Network or database libraries used directly, not through a repository, in "
            f"{plural(len(data_vms), 'ViewModel')}: {short_list(data_vms)}."
        )
    if data_ui:
        report.notes.append(
            f"Network or database libraries used directly in {plural(len(data_ui), 'UI file')}: "
            f"{short_list(data_ui)}."
        )
    _big_files(report, main)
    if report.total:
        tests = [
            f for f in sources.tests(".kt", ".java") if re.search(r"ViewModel\w*Tests?\.", f.name)
        ]
        report.notes.append(
            f"Tests: {plural(len(tests), 'ViewModel test file')} for "
            f"{plural(report.total, 'ViewModel')}."
        )
    return report


# ---- Kotlin Multiplatform -----------------------------------------------------------

SWIFT_BRIDGES = {
    "SKIE": r"co\.touchlab\.skie",
    "KMP-NativeCoroutines": r"com\.rickclephas\.kmp\.nativecoroutines|kmp-nativecoroutines",
    "KMP-ObservableViewModel": r"kmp-observableviewmodel",
}


def kmp(root: Path, sources: Sources | None = None) -> Report:
    sources = sources or Sources(root)
    common = [f for f in sources.main(".kt") if "/commonMain/" in f"/{f.rel}"]
    report = Report("kmp", "shared files", files=len(common))
    shared_ui = [f for f in common if "@Composable" in f.text]
    shared_vms = [f for f in common if KOTLIN_VM.search(f.text)]
    if shared_ui:
        report.add("shared-ui", shared_ui[0].name, count=len(common))
        report.evidence = f"@Composable code in {len(shared_ui)} commonMain files"
    elif shared_vms:
        report.add("shared-logic", shared_vms[0].name, count=len(common))
        report.evidence = f"{plural(len(shared_vms), 'ViewModel')} in commonMain and no shared UI"
    elif common:
        report.add("shared-data", common[0].name, count=len(common))
        report.evidence = f"{len(common)} commonMain files with no ViewModels or UI"
    build = "\n".join(
        f.text for f in sources.files("build.gradle.kts", "build.gradle", ".versions.toml")
    )
    bridges = [name for name, pattern in SWIFT_BRIDGES.items() if re.search(pattern, build)]
    if bridges:
        report.notes.append(f"Swift reaches shared code through: {', '.join(bridges)}.")
    return report


# ---- iOS ----------------------------------------------------------------------------

SWIFT_VM = re.compile(r"\bclass\s+\w*ViewModel\b")
TCA_REDUCER = re.compile(r"@Reducer\b|\bstruct\s+\w+\s*:\s*Reducer\b")
UIKIT_VC = re.compile(
    r"\bclass\s+\w+ViewController\b\s*:|\bclass\s+\w+\s*:\s*[^{\n]*\bUI\w*ViewController\b"
)
SWIFTUI_VIEW = re.compile(r"\bstruct\s+\w+\s*:\s*(?:[\w.]+\s*,\s*)*View\b")
ENV_MODEL = re.compile(r"@Environment\(\s*\w+\.self\s*\)|@Bindable\b")
DEPLOYMENT = re.compile(r"IPHONEOS_DEPLOYMENT_TARGET\s*=\s*\"?(\d+(?:\.\d+)?)")
SPM_PLATFORM = re.compile(r"\.iOS\(\s*\.v(\d+)")


def deployment_target(sources: Sources) -> float | None:
    found = [float(v) for f in sources.files("project.pbxproj") for v in DEPLOYMENT.findall(f.text)]
    found += [
        float(v) for f in sources.files("Package.swift") for v in SPM_PLATFORM.findall(f.text)
    ]
    return min(found) if found else None


def ios(root: Path, sources: Sources | None = None) -> Report:
    sources = sources or Sources(root)
    main = sources.main(".swift")
    report = Report("ios", "screens", files=len(main))
    older, views_with_models = [], []
    for f in main:
        if TCA_REDUCER.search(f.text):
            report.add("tca", f.name)
        if SWIFT_VM.search(f.text) and ("@Observable" in f.text or "ObservableObject" in f.text):
            report.add("mvvm-observable", f.name)
            if "ObservableObject" in f.text:
                older.append(f.name)
        if UIKIT_VC.search(f.text):
            report.add("uikit-existing", f.name)
        if (
            SWIFTUI_VIEW.search(f.text)
            and ENV_MODEL.search(f.text)
            and "viewmodel" not in f.text.lower()
        ):
            views_with_models.append(f.name)
    if not report.counts.get("mvvm-observable") and not report.counts.get("tca"):
        for name in views_with_models:
            report.add("mv", name)
    if older:
        report.notes.append(
            f"ObservableObject, the form from before iOS 17, in {plural(len(older), 'view model')}."
        )
    target = deployment_target(sources)
    if target is not None:
        note = f"Deployment target: iOS {target:g}."
        if target < 17:
            note += " @Observable needs iOS 17, so new view models use ObservableObject."
        report.notes.append(note)
    _big_files(report, main)
    tests = [f for f in sources.tests(".swift") if "XCTestCase" in f.text or "@Test" in f.text]
    if report.total:
        report.notes.append(f"Tests: {plural(len(tests), 'test file')}.")
    return report


# ---- Flutter ------------------------------------------------------------------------

BLOC = re.compile(r"\bclass\s+\w+\s+extends\s+(?:Hydrated)?(?:Bloc|Cubit)\s*<")
RIVERPOD = re.compile(
    r"@[rR]iverpod\b|\bextends\s+(?:Auto)?(?:Family)?(?:Async|Stream)?Notifier\s*<"
    r"|\bextends\s+StateNotifier\s*<"
)
CHANGE_NOTIFIER = re.compile(r"\bclass\s+\w+[^{;]*\b(?:extends|with)\s+ChangeNotifier\b")
GETX = re.compile(r"\bextends\s+(?:GetxController|GetxService|FullLifeCycleController)\b")
MOBX_DART = re.compile(r"\bclass\s+_\w+\s+with\s+Store\b")


def flutter(root: Path, sources: Sources | None = None) -> Report:
    sources = sources or Sources(root)
    main = [f for f in sources.main(".dart") if f.rel.startswith("lib/") or "/lib/" in f.rel]
    report = Report("flutter", "state classes", files=len(main))
    for f in main:
        for pattern, key, is_profile in (
            (BLOC, "bloc", True),
            (RIVERPOD, "riverpod", True),
            (CHANGE_NOTIFIER, "mvvm", True),
            (GETX, "GetX", False),
            (MOBX_DART, "MobX", False),
        ):
            hits = len(pattern.findall(f.text))
            if hits:
                report.add(key, f.name, profile=is_profile, count=hits)
    _big_files(report, main)
    if report.total:
        report.notes.append(f"Tests: {plural(len(sources.tests('.dart')), 'test file')}.")
    return report


# ---- React Native -------------------------------------------------------------------

JS = (".ts", ".tsx", ".js", ".jsx")
REDUX = re.compile(r"\bcreateSlice\s*\(|\bcreateApi\s*\(")
ZUSTAND = re.compile(r"from\s+['\"]zustand(?:/[\w-]+)?['\"]")
TANSTACK = re.compile(r"from\s+['\"]@tanstack/react-query['\"]")
QUERY_HOOK = re.compile(r"\buse(?:Infinite)?Query\s*\(|\buseMutation\s*\(|\bqueryOptions\s*\(")
MST = re.compile(r"\btypes\.model\s*\(")
MOBX_JS = re.compile(r"\bmakeAutoObservable\s*\(|\bmakeObservable\s*\(")
JOTAI = re.compile(r"from\s+['\"]jotai['\"]")


def react_native(root: Path, sources: Sources | None = None) -> Report:
    sources = sources or Sources(root)
    main = [f for f in sources.main(*JS) if not f.rel.startswith(("ios/", "android/"))]
    report = Report("react-native", "state units", files=len(main))
    if (root / "ignite" / "templates").is_dir():
        report.add("ignite", "ignite/templates", count=max(1, len(main)))
        report.evidence = "the ignite/ folder with Ignite's generators"
    for f in main:
        if hits := len(REDUX.findall(f.text)):
            report.add("redux-toolkit", f.name, count=hits)
        if ZUSTAND.search(f.text) or (TANSTACK.search(f.text) and QUERY_HOOK.search(f.text)):
            report.add("feature-expo", f.name)
        if not report.evidence:
            for pattern, key in ((MST, "MobX-State-Tree"), (MOBX_JS, "MobX"), (JOTAI, "Jotai")):
                if hits := len(pattern.findall(f.text)):
                    report.add(key, f.name, profile=False, count=hits)
    if any(f.rel.startswith(("src/features/", "features/")) for f in main):
        report.notes.append("Code is grouped in feature folders.")
    _big_files(report, main)
    return report


ANALYZERS: dict[str, Callable[[Path, Sources | None], Report]] = {
    "android": android,
    "kmp": kmp,
    "ios": ios,
    "flutter": flutter,
    "react-native": react_native,
}


def analyze(root: Path, platforms: list[str], sources: Sources | None = None) -> dict[str, Report]:
    sources = sources or Sources(root)
    return {p: ANALYZERS[p](root, sources) for p in platforms if p in ANALYZERS}
