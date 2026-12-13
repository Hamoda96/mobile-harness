"""Zero-token Flutter gates, run by the harness.

1. `dart analyze` on the project. An error fails the checks when it is in code the change
   reaches (the changed files and every file that imports them); an error elsewhere was
   there before and is only reported. A warning or a lint fails them only on a line the
   change added.
2. `dart format` on the changed Dart files, when the project keeps its code formatted.
3. `flutter test` on the tests the change reaches (all of a package's tests when its
   setup changed). Golden image differences are shown, never enforced, like Android
   screenshots; the pictures are moved out of the repository.
4. When the app's own Android or iOS code changed: `flutter build apk --debug`, and on a
   Mac `flutter build ios --simulator --debug`.

Nothing here runs `pub get`: the change must bring its pubspec.lock with it.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import posixpath
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from ... import proc
from ...config.schema import DEFAULT_DONE
from ...core.locks import file_lock
from ...detectors.base import DiffContext, FileChange, Finding, Severity
from ...paths import global_state_dir
from ...sources import GENERATED
from ..android import checks as android_checks
from ..ios import checks as ios_checks
from ..ios import simulator
from ..results import CheckResult, Problem
from .graph import DartGraph, all_tests, tests_in
from .project import (
    QUIET,
    FlutterProject,
    Sdk,
    arb_locale,
    find_sdk,
    l10n,
    load,
    package_config,
)

SETUP_NAMES = (
    "pubspec.yaml",
    "pubspec.lock",
    "pubspec_overrides.yaml",
    "analysis_options.yaml",
    "build.yaml",
    "dart_test.yaml",
    "l10n.yaml",
)
ANDROID_SUFFIXES = (".kt", ".kts", ".java", ".gradle", ".xml", ".properties", ".toml", ".pro")
IOS_SUFFIXES = (
    ".swift",
    ".m",
    ".mm",
    ".h",
    ".plist",
    ".pbxproj",
    ".xcconfig",
    ".entitlements",
    ".storyboard",
    ".xib",
    ".xcscheme",
)
IOS_NAMES = ("Podfile", "Podfile.lock")
MAX_SELECTED = 30  # more changed files than this: run every test of the packages reached
MAX_TEST_FILES = 40  # more impacted test files than this: run the package's whole suite
MAX_FORMAT_FILES = 200
MAX_BASE_CHECKS = 20  # changed files whose old version is checked for formatting
SAFE_ARG = re.compile(r"^[\w./-]+$")  # safe to pass through a Windows .bat file
NO_TESTS_RAN = 79  # package:test's exit code when no test ran
GOLDEN = re.compile(
    r'Golden "[^"\n]*": [^\n]+|Could not be compared against non-existent file[^\n]*'
)
# `path:line:col: Error: message`, alone on a line or after flutter's "Compilation failed
# for testPath=...: " prefix.
LOAD_ERROR = re.compile(
    r"(?:^|: )(?P<file>(?:[A-Za-z]:)?[^:\n]+?\.dart):(?P<line>\d+):(?P<col>\d+): "
    r"Error: (?P<msg>.+)$",
    re.M,
)
ENVIRONMENT = re.compile(
    r"No Android SDK found|Unable to locate (?:the )?Android SDK|Android SDK not found|"
    r"Could not find an option named|CocoaPods not installed|"
    r"Xcode installation is incomplete|Unable to find a destination matching|"
    r"No space left on device|Unable to tunnel through proxy|"
    r"Could not resolve all (?:files|dependencies)"
)
OFF_MAC = (
    "The app's iOS code changed, and iOS builds need a Mac, so it was not built here. "
    "Build it on a Mac before you ship."
)
NO_SDK = (
    "Flutter was not found. Install it, or FVM if the project pins a version, then run "
    "mobile-harness doctor."
)


@dataclass
class FlutterPlan:
    analyze: bool = False
    lint: bool = True  # warnings and lints on the added lines count
    format: list[str] = field(default_factory=list)  # changed Dart files to check
    tests: dict[str, list[str]] = field(default_factory=dict)  # package folder -> files
    android: bool = False
    ios: bool = False
    reached: set[str] = field(default_factory=set)  # Dart files the change reaches
    setup: set[str] = field(default_factory=set)  # packages whose setup changed
    why: dict[str, str] = field(default_factory=dict)
    changed_files: list[str] = field(default_factory=list)

    @property
    def tasks(self) -> list[str]:
        steps = ["dart analyze"] if self.analyze else []
        if self.format:
            steps.append(f"dart format on {len(self.format)} file(s)")
        for folder, files in self.tests.items():
            what = f"{len(files)} test file(s)" if files else "all tests"
            steps.append(f"flutter test {folder or '.'}: {what}")
        if self.android:
            steps.append("flutter build apk --debug")
        if self.ios:
            steps.append("flutter build ios --simulator --debug")
        return steps


def _native(path: str, folder: str, suffixes: tuple[str, ...], names: tuple[str, ...]) -> bool:
    if not path.startswith(folder) or "/build/" in path or "/.gradle/" in path:
        return False
    return path.endswith(suffixes) or path.rsplit("/", 1)[-1] in names


def _safe(path: str) -> bool:
    return bool(SAFE_ARG.match(path)) and not path.startswith("-")


def plan_checks(
    project: FlutterProject,
    changes: list[tuple[str, str]],
    *,
    analyze: bool = True,
    lint: bool = True,
    tests: bool = True,
    style: bool = True,
    build: bool = True,
    graph: DartGraph | None = None,
) -> FlutterPlan:
    """What to check for a change, given as (path, git status) pairs."""
    plan = FlutterPlan(lint=lint, changed_files=[path for path, _ in changes])
    dart = [path for path, _ in changes if path.endswith(".dart")]
    setup = [path for path, _ in changes if path.rsplit("/", 1)[-1] in SETUP_NAMES]
    arb = [path for path, _ in changes if path.endswith(".arb")]
    android = [p for p, _ in changes if _native(p, "android/", ANDROID_SUFFIXES, ())]
    ios = [p for p, _ in changes if _native(p, "ios/", IOS_SUFFIXES, IOS_NAMES)]
    for path in setup:
        package = project.package_for(path)
        if package is not None:
            plan.setup.add(package.dir)
            plan.why.setdefault(package.dir or ".", f"{path} changed")
    if "" in plan.setup:  # the root's lock file resolves the whole workspace
        plan.setup |= {p.dir for p in project.packages if p.workspace_member}
    if build:
        plan.android = bool(android)
        plan.ios = bool(ios)
    if not (dart or setup or arb):
        return plan
    graph = graph or DartGraph(project)
    seeds = set(dart) | (graph.l10n_users if arb else set())
    plan.reached = graph.reached(seeds)
    plan.analyze = analyze
    if style:
        plan.format = [
            path
            for path, status in changes
            if status in ("A", "M") and path.endswith(".dart") and not path.endswith(GENERATED)
        ][:MAX_FORMAT_FILES]
    if not tests:
        return plan
    many = len(changes) > MAX_SELECTED
    for package in project.packages:
        prefix = package.prefix()
        reaches = any(project.package_for(f) == package for f in plan.reached)
        if package.dir in plan.setup or (many and reaches):
            if all_tests(project.root, prefix):
                plan.tests[package.dir] = []
                plan.why.setdefault(package.dir or ".", "many files changed")
            continue
        files = tests_in(plan.reached, prefix)
        if files:
            plan.tests[package.dir] = [] if len(files) > MAX_TEST_FILES else files
    return plan


# ---- running -----------------------------------------------------------------------------


def state_dir(root: Path) -> Path:
    key = hashlib.sha1(str(root.resolve()).encode()).hexdigest()[:8]
    return global_state_dir() / "flutter" / f"{root.name}-{key}"


class _Paths:
    """Turns the paths Dart tools print into paths from the repository root."""

    def __init__(self, root: Path) -> None:
        self.roots = sorted(
            {str(root).replace("\\", "/"), str(root.resolve()).replace("\\", "/")},
            key=len,
            reverse=True,
        )

    def relative(self, path: str, base: str = "") -> str:
        if path.startswith("file:"):
            path = unquote(urlparse(path).path)
            if re.match(r"^/[A-Za-z]:", path):  # file:///C:/...
                path = path[1:]
        path = path.replace("\\", "/")
        for root in self.roots:
            if path.lower().startswith(root.lower() + "/"):
                return path[len(root) + 1 :]
        if base and not path.startswith("/") and not re.match(r"^[A-Za-z]:", path):
            return posixpath.normpath(f"{base}/{path}")  # printed from a package folder
        return path


def _tail(result: proc.Result, lines: int = 40) -> str:
    return "\n".join((result.stdout + "\n" + result.stderr).strip().splitlines()[-lines:])


def _last_line(result: proc.Result) -> str:
    lines = (result.stderr.strip() or result.stdout.strip()).splitlines()
    return lines[-1][:300] if lines else f"exit code {result.returncode}"


def _added_lines(ctx: DiffContext) -> dict[str, set[int] | None]:
    """The lines each change added (None: a new file, every line is new)."""
    added: dict[str, set[int] | None] = {}
    for change in ctx.changes:
        if change.status == "A":
            added[change.path] = None
        elif change.status != "D":
            added[change.path] = {number for number, _ in change.added}
    return added


def _json_report(text: str) -> dict[str, Any] | None:
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{") and '"diagnostics"' in line:
            try:
                data = json.loads(line)
            except ValueError:
                return None
            return data if isinstance(data, dict) else None
    return None


def analyze(
    project: FlutterProject, plan: FlutterPlan, ctx: DiffContext, sdk: Sdk, timeout_s: float
) -> tuple[list[Problem], list[str]]:
    """The analyzer's problems that this change is responsible for, and notes."""
    out = proc.run(
        [*sdk.dart, "analyze", "--format=json"], cwd=project.root, env=QUIET, timeout=timeout_s
    )
    if out.timed_out:
        return [
            Problem("environment", f"dart analyze did not finish in {timeout_s // 60:.0f} min.")
        ], []
    data = _json_report(out.stdout)
    if data is None:
        return [Problem("environment", f"dart analyze could not run: {_last_line(out)}")], []
    paths = _Paths(project.root)
    added = _added_lines(ctx)
    pubspec_changed = any(path.endswith("pubspec.yaml") for path in plan.changed_files)
    problems: list[Problem] = []
    before: list[str] = []
    for item in data.get("diagnostics") or []:
        if not isinstance(item, dict) or str(item.get("type", "")).upper() == "TODO":
            continue
        location = item.get("location") or {}
        file = paths.relative(str(location.get("file", "")))
        start = (location.get("range") or {}).get("start") or {}
        line = start.get("line") if isinstance(start.get("line"), int) else None
        code = str(item.get("code") or "")
        text = str(item.get("problemMessage") or "").strip()
        text = f"{text} ({code})" if code else text
        if str(item.get("severity", "")).upper() == "ERROR":
            package = project.package_for(file)
            if file in plan.reached or (package is not None and package.dir in plan.setup):
                if code == "uri_does_not_exist" and pubspec_changed and "package:" in text:
                    text += " Run `flutter pub get` after changing pubspec.yaml."
                kind = "lint" if str(item.get("type", "")).upper() == "LINT" else "compile"
                problems.append(Problem(kind, text[:300], file, line))
            else:
                before.append(f"{file}:{line}" if line else file)
        elif plan.lint and file in added and (added[file] is None or line in (added[file] or ())):
            problems.append(Problem("lint", text[:300], file, line))
    notes = []
    if before:
        notes.append(
            f"{len(before)} analyzer error(s) in code this change does not reach, so they "
            f"were there before (first: {before[0]}). They need their own fix."
        )
    return problems, notes


def _format_argv(sdk: Sdk, *extra: str) -> list[str]:
    return [*sdk.dart, "format", "--output=none", "--set-exit-if-changed", *extra]


def _was_formatted(project: FlutterProject, sdk: Sdk, path: str, text: str) -> bool:
    out = proc.run(
        _format_argv(sdk, f"--stdin-name={path}"),
        cwd=project.root,
        env=QUIET,
        timeout=120,
        input_text=text,
    )
    return out.returncode == 0


def _keeps_formatted(project: FlutterProject, ctx: DiffContext, sdk: Sdk) -> bool:
    """Whether the project formats its code: a sample of files the change left alone."""
    changed = {c.path for c in ctx.changes}
    sample = [
        path
        for path in ctx.base_files
        if path.endswith(".dart")
        and not path.endswith(GENERATED)
        and (path.startswith("lib/") or "/lib/" in path)
        and path not in changed
        and _safe(path)
        and (project.root / path).is_file()
    ][:8]
    if not sample:
        return True
    out = proc.run(_format_argv(sdk, *sample), cwd=project.root, env=QUIET, timeout=300)
    return out.returncode == 0


def format_check(
    project: FlutterProject, plan: FlutterPlan, ctx: DiffContext, sdk: Sdk
) -> tuple[list[Problem], list[str]]:
    """Changed files that `dart format` would change. A file that was not formatted
    before the change is left alone; a new file must be formatted when the project is."""
    files = [p for p in plan.format if _safe(p) and (project.root / p).is_file()]
    if not files:
        return [], []
    out = proc.run(_format_argv(sdk, *files), cwd=project.root, env=QUIET, timeout=600)
    if out.timed_out or out.returncode not in (0, 1, 65):  # 65: a file could not be parsed
        return [], [f"dart format could not run, so formatting was not checked: {_last_line(out)}"]
    unformatted = [
        line[len("Changed ") :].strip().replace("\\", "/").removeprefix("./")
        for line in out.stdout.splitlines()
        if line.startswith("Changed ")
    ]
    by_path: dict[str, FileChange] = {c.path: c for c in ctx.changes}
    problems: list[Problem] = []
    project_formats: bool | None = None
    base_checks = 0
    for path in unformatted:
        change = by_path.get(path)
        if change is None:
            continue
        if change.status == "M" and base_checks < MAX_BASE_CHECKS:
            base_checks += 1
            old = ctx.base_text(path)
            if old is None or not _was_formatted(project, sdk, path, old):
                continue
        else:
            if project_formats is None:
                project_formats = _keeps_formatted(project, ctx, sdk)
            if not project_formats:
                continue
        problems.append(Problem("style", f"not formatted: run `dart format {path}`", path))
    return problems, []


@dataclass
class SuiteRun:
    problems: list[Problem] = field(default_factory=list)
    goldens: list[str] = field(default_factory=list)  # golden differences, one line each
    notes: list[str] = field(default_factory=list)
    tail: str = ""
    timed_out: bool = False


def _failure_text(errors: list[str], prints: list[str]) -> str:
    body = errors[0] if errors else ""
    if (not body or body.startswith("Test failed. See exception logs above")) and prints:
        body = "\n".join(prints)
    lines = [
        line.strip()
        for line in body.splitlines()
        if line.strip() and not line.strip().startswith(("═", "When the exception", "#"))
    ]
    start = next((i for i, line in enumerate(lines) if line.startswith("Expected:")), None)
    if start is None:
        start = next((i + 1 for i, line in enumerate(lines) if "was thrown" in line), 0)
    return " / ".join(lines[start : start + 3])[:300]


def parse_test_events(text: str, paths: _Paths, folder: str) -> SuiteRun:
    """Failed tests and golden differences from `flutter test --reporter json`."""
    run = SuiteRun()
    tests: dict[Any, dict[str, Any]] = {}
    errors: dict[Any, list[str]] = {}
    prints: dict[Any, list[str]] = {}
    failed: list[Any] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "testStart" and isinstance(event.get("test"), dict):
            tests[event["test"].get("id")] = event["test"]
        elif kind == "error":
            errors.setdefault(event.get("testID"), []).append(str(event.get("error") or ""))
        elif kind == "print":
            prints.setdefault(event.get("testID"), []).append(str(event.get("message") or ""))
        elif (
            kind == "testDone"
            and event.get("result") in ("failure", "error")
            and not event.get("skipped")
        ):
            failed.append(event.get("testID"))
    for test_id in failed:
        test = tests.get(test_id, {})
        name = str(test.get("name") or "a test")
        found = errors.get(test_id, [])
        if name.startswith("loading "):
            file = paths.relative(name[len("loading ") :].strip(), folder)
            body = "\n".join(found)
            compile_errors = [
                Problem(
                    "compile", m["msg"][:300], paths.relative(m["file"], folder), int(m["line"])
                )
                for m in LOAD_ERROR.finditer(body)
            ]
            first = next((line for line in body.splitlines() if line.strip()), "")
            run.problems += compile_errors or [
                Problem("compile", f"the test file could not load: {first[:250]}", file)
            ]
            continue
        body = "\n".join(found + prints.get(test_id, []))
        if golden := GOLDEN.search(body):
            run.goldens.append(f"{name}: {golden.group(0).strip()[:200]}")
            continue
        url = test.get("root_url") or test.get("url")
        line = test.get("root_line") or test.get("line")
        run.problems.append(
            Problem(
                "test",
                f"{name} failed: {_failure_text(found, prints.get(test_id, []))}".strip()[:300],
                paths.relative(str(url), folder) if url else None,
                line if isinstance(line, int) else None,
            )
        )
    return run


def _failure_images(folder: Path) -> dict[Path, float]:
    """Images in the `failures` folders that golden tests write next to themselves."""
    found: dict[Path, float] = {}
    test_dir = folder / "test"
    if not test_dir.is_dir():
        return found
    for current, dirs, files in os.walk(test_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        if Path(current).name != "failures":
            continue
        for name in files:
            if name.endswith(".png"):
                path = Path(current) / name
                found[path] = path.stat().st_mtime
    return found


def _move_new_images(
    before: dict[Path, float], after: dict[Path, float], package_dir: Path, dest: Path
) -> int:
    """Move the images this run wrote out of the repository, so the change stays as it
    was checked. Folders the run created are removed again."""
    moved = 0
    for path, mtime in after.items():
        if path in before and before[path] >= mtime:
            continue
        target = dest / path.relative_to(package_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(target))
        moved += 1
    existed = {path.parent for path in before}
    for folder in {path.parent for path in after} - existed:
        with contextlib.suppress(OSError):
            folder.rmdir()  # only when empty
    return moved


def run_tests(
    project: FlutterProject, folder: str, files: list[str], sdk: Sdk, timeout_s: float, dest: Path
) -> SuiteRun:
    package_dir = project.root / folder if folder else project.root
    prefix = f"{folder}/" if folder else ""
    args = [path.removeprefix(prefix) for path in files]
    if not all(_safe(arg) for arg in args):
        args = []  # an unusual file name: run the whole suite rather than quote it
    before = _failure_images(package_dir)
    out = proc.run(
        [*sdk.flutter, "test", "--no-pub", "--reporter", "json", *args],
        cwd=package_dir,
        env=QUIET,
        timeout=timeout_s,
    )
    run = parse_test_events(out.stdout, _Paths(project.root), folder)
    after = _failure_images(package_dir)
    if after != before:
        _move_new_images(before, after, package_dir, dest / (folder or "app"))
    run.tail = _tail(out)
    where = folder or "the app"
    if out.timed_out:
        run.timed_out = True
        run.problems.insert(
            0, Problem("environment", f"flutter test did not finish in {timeout_s // 60:.0f} min.")
        )
    elif out.returncode == NO_TESTS_RAN:
        run.notes.append(f"No tests ran in {where}.")
    elif not out.ok and not run.problems and not run.goldens:
        if match := ENVIRONMENT.search(out.stdout + out.stderr):
            run.problems.append(Problem("environment", match.group(0)))
        else:
            run.problems.append(
                Problem("test", f"flutter test failed in {where}; see the end of its output")
            )
    return run


def build_android(project: FlutterProject, sdk: Sdk, timeout_s: float) -> tuple[list[Problem], str]:
    out = proc.run(
        [*sdk.flutter, "build", "apk", "--debug", "--no-pub"],
        cwd=project.root,
        env=QUIET,
        timeout=timeout_s,
    )
    if out.timed_out:
        minutes = f"{timeout_s // 60:.0f}"
        return [Problem("environment", f"flutter build apk did not finish in {minutes} min.")], ""
    if out.ok:
        return [], ""
    text = out.stdout + "\n" + out.stderr
    problems = android_checks.parse_output(text, project.root)
    if not problems and (match := ENVIRONMENT.search(text)):
        problems = [Problem("environment", match.group(0))]
    if not problems:
        problems = [Problem("build", "flutter build apk failed; see the end of its output")]
    return problems, _tail(out)


def build_ios(project: FlutterProject, sdk: Sdk, timeout_s: float) -> tuple[list[Problem], str]:
    out = proc.run(
        [*sdk.flutter, "build", "ios", "--simulator", "--debug", "--no-pub"],
        cwd=project.root,
        env=QUIET,
        timeout=timeout_s,
    )
    if out.timed_out:
        minutes = f"{timeout_s // 60:.0f}"
        return [Problem("environment", f"flutter build ios did not finish in {minutes} min.")], ""
    if out.ok:
        return [], ""
    text = out.stdout + "\n" + out.stderr
    problems = ios_checks.parse_log(text, ios_checks._Files(project.root))
    if not problems and (match := ENVIRONMENT.search(text)):
        problems = [Problem("environment", match.group(0))]
    if not problems:
        problems = [Problem("build", "flutter build ios failed; see the end of its output")]
    return problems, _tail(out)


def _status(problems: list[Problem], timed_out: bool) -> str:
    if timed_out or (problems and all(p.kind == "environment" for p in problems)):
        return "ENVIRONMENT"
    return "FAIL" if problems else "PASS"


def run_checks(
    project: FlutterProject, plan: FlutterPlan, ctx: DiffContext, sdk: Sdk, *, timeout_s: float
) -> CheckResult:
    """Analyze, format, tests, then the native builds. The caller holds the build lock."""
    start = time.monotonic()
    notes = [f"Flutter SDK: {sdk.label}."]

    def result(status: str, problems: list[Problem], tail: str = "") -> CheckResult:
        return CheckResult(status, plan, problems, time.monotonic() - start, tail, notes, "steps")

    if not plan.tasks:
        return CheckResult("SKIPPED", plan, [], 0.0, unit="steps")
    needed = [project.app, *(p for p in project.packages if p.dir in plan.tests)]
    unfetched = sorted({p.dir or "." for p in needed if package_config(project.root, p) is None})
    if unfetched:
        where = ", ".join(unfetched)
        return result(
            "ENVIRONMENT",
            [
                Problem(
                    "environment", f"Packages are not fetched in {where}: run `flutter pub get`."
                )
            ],
        )
    problems: list[Problem] = []
    tail = ""
    if plan.analyze:
        found, more = analyze(project, plan, ctx, sdk, timeout_s)
        problems += found
        notes += more
        if found and all(p.kind == "environment" for p in found):
            return result("ENVIRONMENT", problems)
    if plan.format:
        found, more = format_check(project, plan, ctx, sdk)
        problems += found
        notes += more
    if any(p.kind == "compile" for p in problems):
        if plan.tests or plan.android or plan.ios:
            notes.append("Tests and builds did not run: fix the analyzer errors first.")
        return result("FAIL", problems)
    dest = state_dir(project.root) / "golden-failures"
    shutil.rmtree(dest, ignore_errors=True)
    goldens: list[str] = []
    timed_out = False
    for folder, files in plan.tests.items():
        run = run_tests(project, folder, files, sdk, timeout_s, dest)
        problems += run.problems
        goldens += run.goldens
        notes += run.notes
        timed_out = timed_out or run.timed_out
        tail = run.tail if run.problems else tail
    if plan.android:
        found, build_tail = build_android(project, sdk, timeout_s)
        problems += found
        tail = build_tail or tail
    if plan.ios and not simulator.on_mac():
        notes.append(OFF_MAC)
    elif plan.ios:
        found, build_tail = build_ios(project, sdk, timeout_s)
        problems += found
        tail = build_tail or tail
    checked = result(_status(problems, timed_out), problems, tail)
    if goldens:
        shown = "; ".join(goldens[:5]) + (
            f"; and {len(goldens) - 5} more" if len(goldens) > 5 else ""
        )
        checked.screenshots = {
            "status": "DIFFERENT",
            "message": (
                f"Golden images differ in {len(goldens)} test(s): {shown}. The pictures are in "
                f"{dest}. Expected if the UI was meant to change; only you record new goldens, "
                "after you have looked."
            ),
            "folders": [str(dest)],
        }
    return checked


def check(
    root: Path,
    ctx: DiffContext,
    cfg: dict[str, Any],
    *,
    timeout_s: float,
    wait_for_lock_s: float = 30 * 60,
) -> CheckResult | None:
    """All Flutter gates for a change, or None if this repository is not a Flutter app."""
    project = load(root)
    if project is None:
        return None
    done = cfg.get("checks", {}).get("definition_of_done", list(DEFAULT_DONE))
    plan = plan_checks(
        project,
        [(c.path, c.status) for c in ctx.changes],
        analyze="compile" in done or "lint" in done,
        lint="lint" in done,
        tests="impacted_tests" in done,
        style="style" in done,
        build="compile" in done,
    )
    if not plan.tasks:
        return CheckResult("SKIPPED", plan, [], 0.0, unit="steps")
    sdk = find_sdk(root)
    if sdk is None:
        return CheckResult("ENVIRONMENT", plan, [Problem("environment", NO_SDK)], 0.0, unit="steps")
    lock = global_state_dir() / "locks" / "build.lock"
    with file_lock(lock, f"Flutter checks in {root.name}", timeout_s=wait_for_lock_s, poll_s=2):
        return run_checks(project, plan, ctx, sdk, timeout_s=timeout_s)


# ---- detectors ---------------------------------------------------------------------------


def _arb_keys(text: str | None) -> set[str]:
    try:
        data = json.loads(text or "{}")
    except ValueError:
        return set()
    return {k for k in data if not k.startswith("@")} if isinstance(data, dict) else set()


def _text_at_head(ctx: DiffContext, path: str) -> str:
    for change in ctx.changes:
        if change.path == path:
            return change.new_text or ""
    return ctx.base_text(path) or ""


def arb_parity(ctx: DiffContext, project: FlutterProject) -> list[Finding]:
    """New strings in the template ARB file must be in every other ARB file beside it."""
    deleted = {c.path for c in ctx.changes if c.status == "D"}
    present = (set(ctx.base_files) | {c.path for c in ctx.changes}) - deleted
    findings: list[Finding] = []
    for change in ctx.changes:
        if change.status == "D" or not change.path.endswith(".arb"):
            continue
        folder, _, name = change.path.rpartition("/")
        siblings = sorted(
            p for p in present if p.endswith(".arb") and p.rpartition("/")[0] == folder
        )
        config = l10n(project.root, project.package_for(change.path))
        names = {p.rpartition("/")[2] for p in siblings}
        if (config.configured and folder == config.arb_dir) or config.template in names:
            is_template = name == config.template
        else:
            is_template = arb_locale(name).split("_")[0] == "en"
        if not is_template:
            continue
        added = sorted(_arb_keys(change.new_text) - _arb_keys(ctx.base_text(change.path)))
        if not added:
            continue
        for other in siblings:
            if other == change.path:
                continue
            missing = [key for key in added if key not in _arb_keys(_text_at_head(ctx, other))]
            if missing:
                findings.append(
                    Finding(
                        "i18n",
                        Severity.WARNING,
                        other,
                        f"Missing translations: {', '.join(missing[:10])}.",
                        hint="Add them, or the app shows the template language there.",
                    )
                )
    return findings
