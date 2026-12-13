"""Zero-token React Native gates, run by the harness. Each runs only when the project has
set the tool up, with the copy in its node_modules (never downloaded).

1. `tsc --noEmit`: a type error fails the checks when it is in code the change reaches
   (the changed files and every file that imports them); elsewhere it was there before
   and is only reported.
2. ESLint on the changed files: a problem counts on a line the change added; a file that
   no longer parses always counts.
3. Prettier on the changed files, when the project uses it: a file that was formatted
   before must stay formatted, and a new file must be formatted.
4. Jest on the tests related to the change (`--findRelatedTests`; all of them when the
   setup changed or many files did).
5. When the app's own native code changed: the Android debug build, and on a Mac the iOS
   simulator build. Expo projects whose native folders come from `expo prebuild` have
   none to build.

Nothing here installs packages: the change must bring its lock file with it.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ... import proc
from ...config.schema import DEFAULT_DONE
from ...core.locks import file_lock
from ...detectors.base import DiffContext, FileChange, Finding, Severity
from ...paths import global_state_dir
from ..android import checks as android_checks
from ..flutter.checks import _added_lines, _last_line, _Paths, _status, _tail
from ..ios import checks as ios_checks
from ..ios import simulator
from ..results import CheckResult, Problem
from .graph import SUFFIXES, ImportGraph
from .project import (
    ESLINT_CONFIGS,
    JEST_CONFIGS,
    LOCKS,
    PRETTIER_CONFIGS,
    QUIET,
    TSCONFIG,
    RnProject,
    load,
    locale_of,
    node,
    node_modules,
    tool,
    translation_files,
)

SETUP_NAMES = (
    "package.json",
    TSCONFIG,
    "babel.config.js",
    "babel.config.cjs",
    "metro.config.js",
    "metro.config.cjs",
    "app.json",
    "app.config.js",
    "app.config.ts",
    *(lock for lock, _ in LOCKS),
    *JEST_CONFIGS,
)
STYLE_SETUP = (*ESLINT_CONFIGS, *PRETTIER_CONFIGS, ".prettierignore", ".eslintignore")
ANDROID_SUFFIXES = (
    ".kt",
    ".kts",
    ".java",
    ".gradle",
    ".xml",
    ".properties",
    ".toml",
    ".pro",
)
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
MAX_SELECTED = 30  # more changed files than this: run every test
MAX_FILES = 200  # files passed to ESLint and Prettier at most
MAX_BASE_CHECKS = 20  # changed files whose old version is checked for formatting
TSC_LINE = re.compile(
    r"^(?P<file>[^\s(][^(\n]*)\((?P<line>\d+),(?P<col>\d+)\): error (?P<code>TS\d+): (?P<msg>.*)$"
)
TSC_GLOBAL = re.compile(r"^error (?P<code>TS\d+): (?P<msg>.*)$")
SNAPSHOT = re.compile(
    r"Snapshot name: `[^`\n]+`|New snapshot was not written|toMatch(?:Inline)?Snapshot"
)
ENVIRONMENT = re.compile(
    r"No Android SDK found|SDK location not found|Unable to locate (?:the )?Android SDK|"
    r"Could not find an option named|CocoaPods not installed|Unable to find a destination|"
    r"Xcode installation is incomplete|No space left on device|"
    r"Could not resolve all (?:files|dependencies)|JAVA_HOME is not set|"
    r"Cannot find module '[^']+/node_modules/"
)
OFF_MAC = (
    "The app's iOS code changed, and iOS builds need a Mac, so it was not built here. "
    "Build it on a Mac before you ship."
)
NO_NODE = "Node.js was not found. Install it, then run mobile-harness doctor."
SAFE_ARG = re.compile(r"^[\w@./+-]+$")


@dataclass
class RnPlan:
    typecheck: bool = False
    lint: list[str] = field(default_factory=list)  # changed files for ESLint
    lint_added: bool = True  # problems on added lines count (not only parse errors)
    format: list[str] = field(default_factory=list)  # changed files for Prettier
    tests: list[str] | None = None  # None: no tests; []: all; else related to these files
    android: bool = False
    ios: bool = False
    reached: set[str] = field(default_factory=set)
    setup: bool = False  # package.json, the lock file or a tool's config changed
    why: dict[str, str] = field(default_factory=dict)
    changed_files: list[str] = field(default_factory=list)

    @property
    def tasks(self) -> list[str]:
        steps = ["tsc --noEmit"] if self.typecheck else []
        if self.lint:
            steps.append(f"eslint on {len(self.lint)} file(s)")
        if self.format:
            steps.append(f"prettier on {len(self.format)} file(s)")
        if self.tests is not None:
            steps.append(
                f"jest: tests related to {len(self.tests)} file(s)" if self.tests else "jest: all"
            )
        if self.android:
            steps.append("gradlew app:assembleDebug")
        if self.ios:
            steps.append("xcodebuild (simulator, Debug)")
        return steps


def _native(path: str, folder: str, suffixes: tuple[str, ...], names: tuple[str, ...]) -> bool:
    if not path.startswith(folder) or "/build/" in path or "/Pods/" in path:
        return False
    if "/.gradle/" in path or "/.cxx/" in path:
        return False
    return path.endswith(suffixes) or path.rsplit("/", 1)[-1] in names


def _code(path: str) -> bool:
    return (
        path.endswith(SUFFIXES)
        and not path.startswith(("android/", "ios/"))
        and "node_modules/" not in path
        and not path.endswith(".d.ts")
    )


def plan_checks(
    project: RnProject,
    changes: list[tuple[str, str]],
    *,
    typecheck: bool = True,
    lint: bool = True,
    tests: bool = True,
    style: bool = True,
    build: bool = True,
    graph: ImportGraph | None = None,
) -> RnPlan:
    """What to check for a change, given as (path, git status) pairs."""
    plan = RnPlan(lint_added=lint, changed_files=[path for path, _ in changes])
    code = [path for path, status in changes if _code(path)]
    live = [path for path, status in changes if _code(path) and status != "D"]
    setup = [path for path, _ in changes if path in SETUP_NAMES]
    style_setup = [path for path, _ in changes if path in STYLE_SETUP]
    if setup:
        plan.setup = True
        plan.why["setup"] = f"{setup[0]} changed"
    if build:
        plan.android = project.android and any(
            _native(p, "android/", ANDROID_SUFFIXES, ()) for p, _ in changes
        )
        plan.ios = project.ios and any(
            _native(p, "ios/", IOS_SUFFIXES, IOS_NAMES) for p, _ in changes
        )
    if not (code or setup or style_setup):
        return plan
    if project.typescript and typecheck:
        graph = graph or ImportGraph(project.root)
        plan.reached = graph.reached(set(code))
        plan.typecheck = True
    if project.eslint and (lint or typecheck):
        plan.lint = live[:MAX_FILES]
    if project.prettier and style:
        plan.format = [p for p, s in changes if s in ("A", "M") and _code(p)][:MAX_FILES]
    if tests and project.jest:
        if plan.setup or len(changes) > MAX_SELECTED:
            plan.tests = []
            plan.why.setdefault("tests", "the setup or many files changed")
        elif live:
            plan.tests = live
    return plan


# ---- running -----------------------------------------------------------------------------


def state_dir(root: Path) -> Path:
    key = hashlib.sha1(str(root.resolve()).encode()).hexdigest()[:8]
    return global_state_dir() / "react-native" / f"{root.name}-{key}"


def _node_argv(script: Path) -> list[str]:
    return [node() or "node", str(script)]


def parse_tsc(text: str, paths: _Paths) -> tuple[list[Problem], list[str]]:
    """Located errors and errors with no file (a broken tsconfig, a missing type package)."""
    located: list[Problem] = []
    general: list[str] = []
    last: Problem | None = None
    for raw in text.splitlines():
        if raw.startswith((" ", "\t")) and last is not None and raw.strip():
            continue  # the rest of a long message
        line = raw.strip()
        if match := TSC_LINE.match(line):
            last = Problem(
                "compile",
                f"{match['msg'].strip()} ({match['code']})"[:300],
                paths.relative(match["file"]),
                int(match["line"]),
            )
            located.append(last)
        elif match := TSC_GLOBAL.match(line):
            general.append(f"{match['msg'].strip()} ({match['code']})"[:300])
            last = None
    return located, general


def typecheck(
    project: RnProject, plan: RnPlan, timeout_s: float
) -> tuple[list[Problem], list[str]]:
    script = tool(project.root, "typescript", "tsc")
    if script is None:
        return [Problem("environment", "TypeScript is not installed in node_modules.")], []
    out = proc.run(
        [*_node_argv(script), "--noEmit", "--pretty", "false", "-p", TSCONFIG],
        cwd=project.root,
        env=QUIET,
        timeout=timeout_s,
    )
    if out.timed_out:
        return [Problem("environment", f"tsc did not finish in {timeout_s // 60:.0f} min.")], []
    located, general = parse_tsc(out.stdout + "\n" + out.stderr, _Paths(project.root))
    if out.ok:
        return [], []
    if general and not located:
        problems = [Problem("compile" if plan.setup else "environment", general[0])]
        return problems, [f"tsc: {g}" for g in general[1:3]]
    if not located:
        return [Problem("environment", f"tsc could not run: {_last_line(out)}")], []
    problems: list[Problem] = []
    before: list[str] = []
    for problem in located:
        if plan.setup or (problem.file or "") in plan.reached:
            problems.append(problem)
        else:
            before.append(f"{problem.file}:{problem.line}")
    notes = []
    if before:
        notes.append(
            f"{len(before)} type error(s) in code this change does not reach, so they were "
            f"there before (first: {before[0]}). They need their own fix."
        )
    return problems, notes


def _safe(path: str) -> bool:
    return bool(SAFE_ARG.match(path)) and not path.startswith("-")


def eslint(project: RnProject, plan: RnPlan, ctx: DiffContext) -> tuple[list[Problem], list[str]]:
    script = tool(project.root, "eslint")
    files = [p for p in plan.lint if _safe(p) and (project.root / p).is_file()]
    if script is None or not files:
        note = "ESLint is set up but not installed in node_modules, so lint did not run."
        return [], [note] if script is None and files else []
    out = proc.run(
        [*_node_argv(script), "--format", "json", *files],
        cwd=project.root,
        env=QUIET,
        timeout=900,
    )
    report = None
    for line in reversed(out.stdout.splitlines()):
        if line.strip().startswith("["):
            try:
                report = json.loads(line)
            except ValueError:
                report = None
            break
    if out.timed_out or not isinstance(report, list):
        return [], [f"ESLint could not run, so lint was not checked: {_last_line(out)}"]
    paths = _Paths(project.root)
    added = _added_lines(ctx)
    problems: list[Problem] = []
    for result in report:
        if not isinstance(result, dict):
            continue
        file = paths.relative(str(result.get("filePath", "")))
        for message in result.get("messages") or []:
            if not isinstance(message, dict) or not isinstance(message.get("line"), int):
                continue  # "File ignored ..." and other notes without a place
            text = str(message.get("message", "")).strip()
            rule = message.get("ruleId")
            text = f"{text} ({rule})" if rule else text
            line = message["line"]
            if message.get("fatal"):
                problems.append(Problem("compile", text[:300], file, line))
            elif (
                plan.lint_added
                and file in added
                and (added[file] is None or line in (added[file] or ()))
            ):
                problems.append(Problem("lint", text[:300], file, line))
    return problems, []


def _prettier_argv(script: Path, *extra: str) -> list[str]:
    return [*_node_argv(script), *extra]


def _was_formatted(project: RnProject, script: Path, path: str, text: str) -> bool:
    out = proc.run(
        _prettier_argv(script, "--stdin-filepath", path),
        cwd=project.root,
        env=QUIET,
        timeout=120,
        input_text=text,
    )
    return out.ok and out.stdout == text


def _keeps_formatted(project: RnProject, ctx: DiffContext, script: Path) -> bool:
    changed = {c.path for c in ctx.changes}
    sample = [
        path
        for path in ctx.base_files
        if _code(path)
        and "/" in path  # app code, not root config files
        and path not in changed
        and _safe(path)
        and not path.startswith(("__tests__/", "test/"))
        and (project.root / path).is_file()
    ][:8]
    if not sample:
        return True
    out = proc.run(
        _prettier_argv(script, "--list-different", *sample),
        cwd=project.root,
        env=QUIET,
        timeout=300,
    )
    return out.returncode == 0


def prettier(project: RnProject, plan: RnPlan, ctx: DiffContext) -> tuple[list[Problem], list[str]]:
    script = tool(project.root, "prettier")
    files = [p for p in plan.format if _safe(p) and (project.root / p).is_file()]
    if script is None or not files:
        return [], []
    out = proc.run(
        _prettier_argv(script, "--list-different", *files),
        cwd=project.root,
        env=QUIET,
        timeout=600,
    )
    if out.timed_out or out.returncode not in (0, 1, 2):
        return [], [f"Prettier could not run, so formatting was not checked: {_last_line(out)}"]
    different = {
        line.strip().replace("\\", "/").removeprefix("./")
        for line in out.stdout.splitlines()
        if line.strip() and not line.startswith("[")
    }
    by_path: dict[str, FileChange] = {c.path: c for c in ctx.changes}
    problems: list[Problem] = []
    project_formats: bool | None = None
    base_checks = 0
    for path in files:
        change = by_path.get(path)
        if path not in different or change is None:
            continue
        if change.status == "M" and base_checks < MAX_BASE_CHECKS:
            base_checks += 1
            old = ctx.base_text(path)
            if old is None or not _was_formatted(project, script, path, old):
                continue
        else:
            if project_formats is None:
                project_formats = _keeps_formatted(project, ctx, script)
            if not project_formats:
                continue
        problems.append(Problem("style", f"not formatted: run `npx prettier --write {path}`", path))
    return problems, []


@dataclass
class JestRun:
    problems: list[Problem] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    tail: str = ""
    timed_out: bool = False


def _first_lines(text: str, count: int = 3) -> str:
    lines = [
        line.strip()
        for line in re.sub(r"\x1b\[[0-9;]*m", "", text).splitlines()
        if line.strip()
        and not line.strip().startswith(("at ", "●", "|", ">"))
        and not re.match(r"^\d+ \|", line.strip())
    ]
    return " / ".join(lines[:count])[:300]


def parse_jest(report: dict[str, Any], paths: _Paths) -> list[Problem]:
    problems: list[Problem] = []
    for suite in report.get("testResults") or []:
        if not isinstance(suite, dict):
            continue
        file = paths.relative(str(suite.get("name", "")))
        assertions = [a for a in suite.get("assertionResults") or [] if isinstance(a, dict)]
        failed = [a for a in assertions if a.get("status") == "failed"]
        if suite.get("status") == "failed" and not failed:
            message = str(suite.get("message") or "")
            where = re.search(r"\(([^()\s]+?):(\d+):(\d+)\)", message)
            problems.append(
                Problem(
                    "compile",
                    f"the test file could not run: {_first_lines(message, 2)}",
                    paths.relative(where.group(1)) if where else file,
                    int(where.group(2)) if where else None,
                )
            )
            continue
        for test in failed:
            name = str(test.get("fullName") or test.get("title") or "a test")
            body = "\n".join(str(m) for m in test.get("failureMessages") or [])
            location = test.get("location") if isinstance(test.get("location"), dict) else {}
            line = location.get("line") if isinstance(location.get("line"), int) else None
            text = f"{name} failed: {_first_lines(body)}"
            if SNAPSHOT.search(body):
                text += (
                    " (a snapshot: if the UI was meant to change, update it with "
                    f"`npx jest -u {file}` and show the .snap diff)"
                )
            problems.append(Problem("test", text[:400], file, line))
    return problems


def run_jest(project: RnProject, plan: RnPlan, timeout_s: float) -> JestRun:
    run = JestRun()
    script = tool(project.root, "jest")
    if script is None:
        run.problems.append(Problem("environment", "Jest is set up but not installed."))
        return run
    files = list(plan.tests or [])
    if not all(_safe(p) for p in files):
        files = []  # an unusual file name: run every test rather than quote it
    with tempfile.TemporaryDirectory(prefix="mh-jest-") as folder:
        report_path = Path(folder) / "jest.json"
        argv = [
            *_node_argv(script),
            "--ci",
            "--json",
            f"--outputFile={report_path}",
            "--testLocationInResults",
            "--watchman=false",
            "--passWithNoTests",
        ]
        if files:
            argv += ["--findRelatedTests", *files]
        out = proc.run(argv, cwd=project.root, env=QUIET, timeout=timeout_s)
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            report = None
    run.tail = _tail(out)
    if out.timed_out:
        run.timed_out = True
        minutes = f"{timeout_s // 60:.0f}"
        run.problems.append(Problem("environment", f"jest did not finish in {minutes} min."))
        return run
    if not isinstance(report, dict):
        if match := ENVIRONMENT.search(out.stdout + out.stderr):
            run.problems.append(Problem("environment", match.group(0)))
        elif not out.ok:
            run.problems.append(Problem("test", f"jest could not run: {_last_line(out)}"))
        return run
    run.problems = parse_jest(report, _Paths(project.root))
    if not report.get("numTotalTestSuites"):
        run.notes.append("No tests are related to this change.")
    elif not out.ok and not run.problems:
        run.problems.append(Problem("test", "jest failed; see the end of its output"))
    return run


def build_android(project: RnProject, timeout_s: float) -> tuple[list[Problem], str]:
    folder = project.root / "android"
    wrapper = folder / ("gradlew.bat" if sys.platform == "win32" else "gradlew")
    if not wrapper.is_file():
        return [Problem("environment", "android/gradlew is missing, so Android was not built.")], ""
    out = proc.run(
        [str(wrapper), "--console=plain", "app:assembleDebug"],
        cwd=folder,
        env=QUIET,
        timeout=timeout_s,
    )
    if out.timed_out:
        minutes = f"{timeout_s // 60:.0f}"
        return [Problem("environment", f"The Android build did not finish in {minutes} min.")], ""
    if out.ok:
        return [], ""
    text = out.stdout + "\n" + out.stderr
    problems = android_checks.parse_output(text, project.root)
    if not problems and (match := ENVIRONMENT.search(text)):
        problems = [Problem("environment", match.group(0))]
    return problems or [Problem("build", "The Android build failed; see its output")], _tail(out)


def ios_workspace(project: RnProject) -> Path | None:
    found = sorted((project.root / "ios").glob("*.xcworkspace"))
    return found[0] if found else None


def build_ios(project: RnProject, timeout_s: float) -> tuple[list[Problem], str]:
    workspace = ios_workspace(project)
    if workspace is None or not (project.root / "ios" / "Pods").is_dir():
        return [
            Problem(
                "environment",
                "iOS pods are not installed: run `npx pod-install` (or `cd ios && pod install`).",
            )
        ], ""
    argv = [
        "xcodebuild",
        "-workspace",
        str(workspace.relative_to(project.root)),
        "-scheme",
        workspace.stem,
        "-configuration",
        "Debug",
        "-sdk",
        "iphonesimulator",
        "-destination",
        "generic/platform=iOS Simulator",
        "-derivedDataPath",
        str(state_dir(project.root) / "DerivedData"),
        "CODE_SIGNING_ALLOWED=NO",
        "build",
    ]
    out = proc.run(argv, cwd=project.root, env=QUIET, timeout=timeout_s)
    if out.timed_out:
        minutes = f"{timeout_s // 60:.0f}"
        return [Problem("environment", f"The iOS build did not finish in {minutes} min.")], ""
    if out.ok:
        return [], ""
    text = out.stdout + "\n" + out.stderr
    problems = ios_checks.parse_log(text, ios_checks._Files(project.root))
    if not problems and (match := ENVIRONMENT.search(text)):
        problems = [Problem("environment", match.group(0))]
    return problems or [Problem("build", "The iOS build failed; see its output")], _tail(out)


def run_checks(
    project: RnProject, plan: RnPlan, ctx: DiffContext, *, timeout_s: float
) -> CheckResult:
    """Types, lint, formatting, tests, then the native builds. The caller holds the lock."""
    start = time.monotonic()
    notes = [f"Packages: {project.manager}{', Expo' if project.expo else ''}."]

    def result(status: str, problems: list[Problem], tail: str = "") -> CheckResult:
        return CheckResult(status, plan, problems, time.monotonic() - start, tail, notes, "steps")

    if not plan.tasks:
        return CheckResult("SKIPPED", plan, [], 0.0, unit="steps")
    js = plan.typecheck or plan.lint or plan.format or plan.tests is not None
    if js and project.pnp:
        notes.append(
            "Yarn Plug'n'Play has no node_modules folder, so the JavaScript checks did not run."
        )
        js = False
    elif js and node_modules(project.root) is None:
        install = {
            "npm": "npm ci",
            "yarn": "yarn install",
            "pnpm": "pnpm install",
            "bun": "bun install",
        }
        return result(
            "ENVIRONMENT",
            [
                Problem(
                    "environment",
                    f"Packages are not installed: run `{install.get(project.manager, 'npm ci')}`.",
                )
            ],
        )
    problems: list[Problem] = []
    tail = ""
    if js and plan.typecheck:
        found, more = typecheck(project, plan, timeout_s)
        problems += found
        notes += more
        if found and all(p.kind == "environment" for p in found):
            return result("ENVIRONMENT", problems)
    if js and plan.lint:
        found, more = eslint(project, plan, ctx)
        problems += found
        notes += more
    if js and plan.format:
        found, more = prettier(project, plan, ctx)
        problems += found
        notes += more
    if any(p.kind == "compile" for p in problems):
        if plan.tests is not None or plan.android or plan.ios:
            notes.append("Tests and builds did not run: fix the type errors first.")
        return result("FAIL", problems)
    timed_out = False
    if js and plan.tests is not None:
        run = run_jest(project, plan, timeout_s)
        problems += run.problems
        notes += run.notes
        timed_out = run.timed_out
        tail = run.tail if run.problems else tail
    if plan.android:
        found, build_tail = build_android(project, timeout_s)
        problems += found
        tail = build_tail or tail
    if plan.ios and not simulator.on_mac():
        notes.append(OFF_MAC)
    elif plan.ios:
        found, build_tail = build_ios(project, timeout_s)
        problems += found
        tail = build_tail or tail
    return result(_status(problems, timed_out), problems, tail)


def check(
    root: Path,
    ctx: DiffContext,
    cfg: dict[str, Any],
    *,
    timeout_s: float,
    wait_for_lock_s: float = 30 * 60,
) -> CheckResult | None:
    """All React Native gates for a change, or None if this is not a React Native app."""
    project = load(root)
    if project is None:
        return None
    done = cfg.get("checks", {}).get("definition_of_done", list(DEFAULT_DONE))
    plan = plan_checks(
        project,
        [(c.path, c.status) for c in ctx.changes],
        typecheck="compile" in done,
        lint="lint" in done,
        tests="impacted_tests" in done,
        style="style" in done,
        build="compile" in done,
    )
    if not plan.tasks:
        return CheckResult("SKIPPED", plan, [], 0.0, unit="steps")
    if node() is None:
        return CheckResult(
            "ENVIRONMENT", plan, [Problem("environment", NO_NODE)], 0.0, unit="steps"
        )
    lock = global_state_dir() / "locks" / "build.lock"
    with file_lock(
        lock, f"React Native checks in {root.name}", timeout_s=wait_for_lock_s, poll_s=2
    ):
        return run_checks(project, plan, ctx, timeout_s=timeout_s)


# ---- detectors ---------------------------------------------------------------------------

PLURAL = re.compile(r"_(?:zero|one|two|few|many|other)$")


def _keys(text: str | None) -> set[str]:
    """Flat keys of a translation file (a.b.c), plural forms counted once (i18next)."""
    try:
        data = json.loads(text or "{}")
    except ValueError:
        return set()
    found: set[str] = set()

    def walk(node: Any, prefix: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                walk(value, f"{prefix}.{key}" if prefix else str(key))
        elif prefix:
            found.add(PLURAL.sub("", prefix))

    if isinstance(data, dict):
        walk(data, "")
    return found


def _text_at_head(ctx: DiffContext, path: str) -> str:
    for change in ctx.changes:
        if change.path == path:
            return change.new_text or ""
    return ctx.base_text(path) or ""


def translations_parity(ctx: DiffContext) -> list[Finding]:
    """New strings in the English translation file must be in every other language's."""
    deleted = {c.path for c in ctx.changes if c.status == "D"}
    present = sorted((set(ctx.base_files) | {c.path for c in ctx.changes}) - deleted)
    groups = translation_files([p for p in present if p.endswith(".json")])
    findings: list[Finding] = []
    for files in groups.values():
        english = [p for p in files if locale_of(p).split("-")[0].split("_")[0] == "en"]
        source = next((p for p in english if locale_of(p) == "en"), english[0] if english else "")
        change = next((c for c in ctx.changes if c.path == source and c.status != "D"), None)
        if change is None:
            continue
        added = sorted(_keys(change.new_text) - _keys(ctx.base_text(source)))
        if not added:
            continue
        for other in files:
            if other == source or other in english:
                continue
            missing = [key for key in added if key not in _keys(_text_at_head(ctx, other))]
            if missing:
                findings.append(
                    Finding(
                        "i18n",
                        Severity.WARNING,
                        other,
                        f"Missing translations: {', '.join(missing[:10])}.",
                        hint="Add them, or the app shows the key or the English text there.",
                    )
                )
    return findings
