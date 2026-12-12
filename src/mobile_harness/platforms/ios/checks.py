"""Zero-token iOS gates, run by the harness on a Mac.

1. A project made with XcodeGen or Tuist is generated first.
2. SwiftLint runs on the changed Swift files, when the project uses it.
3. xcodebuild builds the scheme on a simulator and runs only the test targets the change
   can affect. Problems are read from the result bundle (xcresulttool), with a file and a
   line, and from the log when there is no bundle.

Off a Mac the checks are skipped, and the report says so.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from ... import proc
from ...core.locks import file_lock
from ...detectors.base import DiffContext, Finding, Severity
from ...paths import global_state_dir
from ..detect import source_files
from ..results import CheckResult, Problem
from . import plist, simulator
from .project import IosProject, load

CODE_SUFFIXES = (".swift", ".m", ".mm", ".h", ".c", ".cc", ".cpp", ".metal")
RESOURCE_SUFFIXES = (
    ".storyboard",
    ".xib",
    ".plist",
    ".strings",
    ".stringsdict",
    ".xcstrings",
    ".entitlements",
    ".xcprivacy",
    ".intentdefinition",
    ".xcdatamodel",
    "/contents",
)
SETUP_NAMES = (
    "project.pbxproj",
    "Package.swift",
    "Package.resolved",
    "Podfile",
    "Podfile.lock",
    "Cartfile.resolved",
    "project.yml",
    "project.yaml",
    "Project.swift",
    "Workspace.swift",
)
SETUP_SUFFIXES = (".xcconfig", ".xctestplan", ".xcscheme")
OFF_MAC = (
    "iOS checks need a Mac with Xcode, so they were skipped here. "
    "Build and test on a Mac before you ship."
)
ENVIRONMENT = re.compile(
    r"Unable to find a destination matching|does not contain a scheme named|"
    r"requires Xcode, but active developer directory|xcode-select: error|"
    r"Could not resolve package dependencies|must be enabled before it can be used|"
    r"No space left on device|Unable to boot|CoreSimulatorService|"
    r"Failed to install or launch the test runner|The test runner hung|"
    r"requires a development team|Please download and install the platform|"
    r"Unable to tunnel through proxy|The network connection was lost"
)
COMPILE_LINE = re.compile(
    r"^(?P<file>/[^:]+):(?P<line>\d+):(?:\d+:)? (?:fatal )?error: (?P<msg>.+)$"
)
XCTEST_LINE = re.compile(
    r"^(?P<file>/[^:]+):(?P<line>\d+): error: -\[(?P<suite>[\w.]+) (?P<test>\w+)\] : (?P<msg>.+)$"
)
SWIFT_TESTING_LINE = re.compile(
    r"Test (?P<test>.+?) recorded an issue at (?P<file>[^:\s]+):(?P<line>\d+)(?::\d+)?: "
    r"(?P<msg>.+)$"
)
FAILURE_MESSAGE = re.compile(r"^(?P<file>[^:]+\.(?:swift|m|mm)):(?P<line>\d+): (?P<msg>.+)$", re.S)
TOOLS = {
    "xcodegen": ("XcodeGen", ["generate"], "brew install xcodegen"),
    "tuist": ("Tuist", ["generate", "--no-open"], "see tuist.dev to install it"),
}


@dataclass
class IosPlan:
    scheme: str
    container: str
    build: bool = False
    tests: list[str] = field(default_factory=list)  # test targets for -only-testing
    lint: list[str] = field(default_factory=list)  # Swift files for SwiftLint
    why: dict[str, str] = field(default_factory=dict)
    changed_files: list[str] = field(default_factory=list)

    @property
    def tasks(self) -> list[str]:
        steps = [f"SwiftLint on {len(self.lint)} file(s)"] if self.lint else []
        if self.build:
            steps.append(f"xcodebuild {'test' if self.tests else 'build'} -scheme {self.scheme}")
        return steps + [f"test {name}" for name in self.tests]


def _relevant(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return path.endswith(CODE_SUFFIXES + RESOURCE_SUFFIXES + SETUP_SUFFIXES) or (
        name in SETUP_NAMES or ".xcassets/" in path or ".xcdatamodeld/" in path
    )


def plan_checks(
    project: IosProject,
    changed_files: list[str],
    scheme_name: str = "",
    *,
    tests: bool = True,
    lint: bool = True,
    shared: bool = False,
) -> IosPlan:
    """What to build and test for a change. `shared`: Kotlin Multiplatform code that the
    app builds into its framework changed, so the app must build again."""
    scheme = project.scheme(scheme_name)
    apps = [t.name for t in project.apps()]
    root_package = next((p.name for p in project.packages if not p.dir), "")
    name = scheme.name if scheme else (scheme_name or (apps[0] if apps else root_package))
    plan = IosPlan(scheme=name, container=project.container, changed_files=list(changed_files))
    owners: set[str] = set()
    packages: set[str] = set()
    setup = False
    for path in changed_files:
        found = project.owners(path)
        owners |= found
        plan.why.update({target: "changed" for target in found if target not in plan.why})
        if (package := project.package_for(path)) is not None:
            packages.add(package.dir)
        if path.rsplit("/", 1)[-1] in SETUP_NAMES or path.endswith(SETUP_SUFFIXES):
            setup = True
        plan.build = plan.build or bool(found) or _relevant(path)
    app = scheme.launch if scheme is not None and scheme.launch else (apps[0] if apps else "")
    if shared and app:
        plan.build = True
        plan.why.setdefault(app, "shared Kotlin code changed")
    if setup:
        owners |= set(project.targets)
        plan.why.update({t: "project setup changed" for t in project.targets if t not in plan.why})
    impacted = owners | project.dependents(owners)
    plan.why.update({t: "depends on a changed target" for t in impacted if t not in plan.why})
    if scheme is not None:
        candidates = list(scheme.tests)
    else:  # Xcode's own scheme for an app runs the test targets hosted by that app
        candidates = [t for t, target in project.targets.items() if target.is_test]
        candidates += [t for p in project.packages if not p.dir for t in p.tests]
    package_tests = {t for p in project.packages if p.dir in packages for t in p.tests}
    for test in candidates if tests and plan.build else []:
        target = project.targets.get(test)
        if setup:
            plan.tests.append(test)  # the build setup changed: every test of the scheme
        elif target is not None and target.is_ui_test and test not in owners:
            continue  # UI tests are slow: only when they changed themselves
        elif test in impacted or test in package_tests:
            plan.tests.append(test)
    if lint and plan.build and (project.root / ".swiftlint.yml").exists():
        plan.lint = [
            p for p in changed_files if p.endswith(".swift") and (project.root / p).exists()
        ]
    return plan


# ---- running -----------------------------------------------------------------------------


def state_dir(root: Path) -> Path:
    key = hashlib.sha1(str(root.resolve()).encode()).hexdigest()[:8]
    return global_state_dir() / "ios" / f"{root.name}-{key}"


def xcodebuild_argv(
    plan: IosPlan, destination: str, folder: Path, *, result_bundle: bool = True
) -> list[str]:
    argv = ["xcodebuild"]
    if plan.container.endswith(".xcworkspace"):
        argv += ["-workspace", plan.container]
    elif plan.container.endswith(".xcodeproj"):
        argv += ["-project", plan.container]
    argv += ["-scheme", plan.scheme, "-destination", destination]
    argv += ["-derivedDataPath", str(folder / "DerivedData")]
    if result_bundle:
        argv += ["-resultBundlePath", str(folder / "last.xcresult")]
    argv += [f"-only-testing:{name}" for name in plan.tests]
    return [*argv, "test" if plan.tests else "build"]


def _xcresult(args: list[str], bundle: Path) -> dict[str, Any] | None:
    out = proc.run(
        ["xcrun", "xcresulttool", *args, "--path", str(bundle), "--compact"], timeout=180
    )
    if not out.ok:
        return None
    try:
        data = json.loads(out.stdout)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


class _Files:
    """Turns the file names xcodebuild prints into paths inside the repository."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.root_text = str(root.resolve()).replace("\\", "/")
        self._by_name: dict[str, list[str]] | None = None

    def relative(self, path: str) -> str:
        path = unquote(path).replace("\\", "/")
        if path.startswith(self.root_text + "/"):
            return path[len(self.root_text) + 1 :]
        if "/" not in path:
            if self._by_name is None:
                self._by_name = {}
                for found in source_files(self.root, (".swift", ".m", ".mm")):
                    rel = found.relative_to(self.root).as_posix()
                    self._by_name.setdefault(found.name, []).append(rel)
            matches = self._by_name.get(path, [])
            if len(matches) == 1:
                return matches[0]
        return path


def _source(url: str, files: _Files) -> tuple[str | None, int | None]:
    if not url.startswith("file://"):
        return None, None
    path, _, fragment = url[len("file://") :].partition("#")
    line = re.search(r"StartingLineNumber=(\d+)", fragment)
    return files.relative(path), (int(line.group(1)) + 1 if line else None)


def _test_problems(nodes: list[dict[str, Any]], files: _Files) -> list[Problem]:
    problems: list[Problem] = []

    def walk(items: list[dict[str, Any]], suite: str, case: str) -> None:
        for node in items:
            kind, name = node.get("nodeType", ""), node.get("name", "")
            here_suite, here_case = suite, case
            if kind == "Test Suite":
                here_suite = name
            elif kind == "Test Case":
                here_case = name
                failed = node.get("result") == "Failed"
                messages = [c for c in node.get("children") or [] if _is_message(c)]
                if failed and not messages:
                    problems.append(Problem("test", f"{suite}.{name} failed"))
            elif kind == "Failure Message" and case:
                match = FAILURE_MESSAGE.match(name)
                text = match["msg"] if match else name
                problems.append(
                    Problem(
                        "test",
                        f"{suite}.{case} failed: {text.strip()[:300]}",
                        files.relative(match["file"]) if match else None,
                        int(match["line"]) if match else None,
                    )
                )
            walk(node.get("children") or [], here_suite, here_case)

    walk(nodes, "", "")
    return problems


def _is_message(node: dict[str, Any]) -> bool:
    if node.get("nodeType") == "Failure Message":
        return True
    return any(_is_message(c) for c in node.get("children") or [])


def from_bundle(bundle: Path, files: _Files) -> list[Problem] | None:
    """Problems from the result bundle, or None when it cannot be read."""
    build = _xcresult(["get", "build-results"], bundle)
    if build is None:
        return None
    problems = []
    for issue in build.get("errors", []):
        file, line = _source(issue.get("sourceURL", ""), files)
        message = str(issue.get("message", "")).strip()
        kind = "environment" if ENVIRONMENT.search(message) else "compile"
        problems.append(Problem(kind, message[:300], file, line))
    tests = _xcresult(["get", "test-results", "tests"], bundle)
    if tests is not None:
        problems += _test_problems(tests.get("testNodes", []), files)
    return problems


def parse_log(text: str, files: _Files) -> list[Problem]:
    problems: list[Problem] = []
    seen: set[str] = set()
    for raw in text.splitlines():
        line = raw.strip()
        problem = None
        if match := XCTEST_LINE.match(line):
            problem = Problem(
                "test",
                f"{match['suite']}.{match['test']} failed: {match['msg']}",
                files.relative(match["file"]),
                int(match["line"]),
            )
        elif match := COMPILE_LINE.match(line):
            problem = Problem(
                "compile", match["msg"], files.relative(match["file"]), int(match["line"])
            )
        elif match := SWIFT_TESTING_LINE.search(line):
            problem = Problem(
                "test",
                f"{match['test']} failed: {match['msg']}",
                files.relative(match["file"]),
                int(match["line"]),
            )
        elif ENVIRONMENT.search(line):
            problem = Problem("environment", line[:300])
        elif line.startswith("xcodebuild: error:"):
            problem = Problem("build", line[len("xcodebuild: error:") :].strip()[:300])
        if problem and problem.short() not in seen:
            seen.add(problem.short())
            problems.append(problem)
    return problems


def swiftlint(root: Path, paths: list[str]) -> tuple[list[Problem], list[str]]:
    """SwiftLint errors in the changed files, with the project's own configuration."""
    exe = shutil.which("swiftlint")
    if exe is None and (root / "Pods/SwiftLint/swiftlint").exists():
        exe = str(root / "Pods/SwiftLint/swiftlint")
    if exe is None:
        return [], ["SwiftLint is configured but not installed, so style was not checked."]
    out = proc.run(
        [exe, "lint", "--reporter", "json", "--quiet", "--force-exclude", *paths],
        cwd=root,
        timeout=600,
    )
    try:
        found = json.loads(out.stdout or "[]")
    except ValueError:
        tail = (out.stderr or out.stdout).strip().splitlines()[-1:] or ["no output"]
        return [], [f"SwiftLint could not run: {tail[0][:200]}"]
    files = _Files(root)
    problems = [
        Problem(
            "lint",
            f"{item.get('reason', '')} ({item.get('rule_id', '?')})",
            files.relative(str(item.get("file", ""))),
            item.get("line"),
        )
        for item in found
        if str(item.get("severity", "")).lower() == "error"
    ]
    return problems, []


def generate(root: Path, kind: str, timeout_s: float) -> Problem | None:
    """Regenerate the Xcode project from its XcodeGen or Tuist spec."""
    name, args, install = TOOLS[kind]
    exe = shutil.which(kind)
    if exe is None:
        return Problem("environment", f"This project is made with {name}; install it ({install}).")
    out = proc.run([exe, *args], cwd=root, timeout=timeout_s)
    if out.ok:
        return None
    tail = (out.stdout + out.stderr).strip().splitlines()[-1:] or ["no output"]
    kind_of = "environment" if "tuist install" in out.stdout + out.stderr else "build"
    return Problem(kind_of, f"{name} could not generate the project: {tail[0][:300]}")


def run_checks(
    root: Path, plan: IosPlan, *, timeout_s: float = 20 * 60, simulator_name: str = ""
) -> CheckResult:
    """SwiftLint, then xcodebuild. The caller holds the machine's build lock."""
    if not plan.tasks:
        return CheckResult("SKIPPED", plan, [], 0.0, unit="steps")
    start = time.monotonic()
    problems: list[Problem] = []
    notes: list[str] = []
    if plan.lint:
        found, lint_notes = swiftlint(root, plan.lint)
        problems += found
        notes += lint_notes
    if not plan.build:
        status = "FAIL" if problems else "PASS"
        return CheckResult(status, plan, problems, time.monotonic() - start, "", notes, "steps")
    chosen = simulator.choose(simulator.available(), simulator_name)
    if chosen is None:
        wanted = f"named {simulator_name} " if simulator_name else ""
        problem = Problem(
            "environment",
            f"No iOS simulator {wanted}is available. Add one in Xcode (Settings > Components).",
        )
        return CheckResult(
            "ENVIRONMENT", plan, [problem], time.monotonic() - start, "", notes, "steps"
        )
    folder = state_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    bundle = folder / "last.xcresult"
    shutil.rmtree(bundle, ignore_errors=True)
    argv = xcodebuild_argv(plan, simulator.destination(chosen), folder)
    result = proc.run(argv, cwd=root, timeout=timeout_s)
    output = result.stdout + "\n" + result.stderr
    files = _Files(root)
    found = from_bundle(bundle, files) if bundle.exists() else None
    if found is None:
        found = parse_log(output, files)
    elif not found and not result.ok:
        found = [p for p in parse_log(output, files) if p.kind in ("environment", "build")]
    problems += found
    tail = "\n".join(output.strip().splitlines()[-40:])
    duration = time.monotonic() - start
    if result.timed_out:
        problems.insert(
            0, Problem("environment", f"xcodebuild did not finish in {timeout_s // 60:.0f} min.")
        )
        status = "ENVIRONMENT"
    elif result.ok and not problems:
        status = "PASS"
    elif problems and all(p.kind == "environment" for p in problems):
        status = "ENVIRONMENT"
    else:
        status = "FAIL"
        if not problems:
            problems = [Problem("build", "xcodebuild failed; see the end of its output")]
    notes.append(f"Simulator: {chosen.label}.")
    return CheckResult(status, plan, problems, duration, tail, notes, "steps")


def check(
    root: Path,
    changed: list[str],
    cfg: dict[str, Any],
    *,
    timeout_s: float,
    wait_for_lock_s: float = 30 * 60,
    shared: bool = False,
) -> CheckResult | None:
    """All iOS gates for a change, or None if this repository has no iOS project.
    `shared`: the change reaches Kotlin Multiplatform code the app builds."""
    project = load(root)
    if project is None:
        return None
    done = cfg.get("checks", {}).get("definition_of_done", [])
    ios_cfg = cfg.get("ios", {})
    if not simulator.on_mac():
        plan = plan_checks(project, changed, str(ios_cfg.get("scheme") or ""), shared=shared)
        if not plan.tasks:
            return CheckResult("SKIPPED", plan, [], 0.0, unit="steps")
        return CheckResult("SKIPPED", plan, [], 0.0, notes=[OFF_MAC], unit="steps")
    lock = global_state_dir() / "locks" / "build.lock"
    with file_lock(lock, f"Xcode build in {root.name}", timeout_s=wait_for_lock_s, poll_s=2):
        if project.generator and any(_relevant(p) for p in changed):
            problem = generate(root, project.generator, timeout_s)
            if problem is not None:
                status = "ENVIRONMENT" if problem.kind == "environment" else "FAIL"
                plan = IosPlan(scheme="", container=project.container, changed_files=changed)
                return CheckResult(status, plan, [problem], 0.0, unit="steps")
            project = load(root) or project
        plan = plan_checks(
            project,
            changed,
            str(ios_cfg.get("scheme") or ""),
            tests="impacted_tests" in done,
            lint="lint" in done,
            shared=shared,
        )
        return run_checks(
            root, plan, timeout_s=timeout_s, simulator_name=str(ios_cfg.get("simulator") or "")
        )


# ---- detectors ---------------------------------------------------------------------------


def _catalog(text: str | None) -> dict[str, Any]:
    try:
        data = json.loads(text or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


STRINGS_KEY = re.compile(r'^\s*"((?:[^"\\]|\\.)+)"\s*=', re.M)


def strings_parity(ctx: DiffContext) -> list[Finding]:
    """New strings must be translated into every language the project already has."""
    findings: list[Finding] = []
    for change in ctx.changes:
        if change.status == "D":
            continue
        if change.path.endswith(".xcstrings"):
            new = _catalog(change.new_text)
            old = _catalog(ctx.base_text(change.path)).get("strings", {})
            strings = new.get("strings", {})
            source = new.get("sourceLanguage", "en")
            languages = {
                lang for entry in strings.values() for lang in entry.get("localizations", {})
            } - {source}
            missing: dict[str, list[str]] = {}
            for key, entry in strings.items():
                if key in old or entry.get("shouldTranslate") is False:
                    continue
                for lang in sorted(languages - set(entry.get("localizations", {}))):
                    missing.setdefault(lang, []).append(key)
            for lang, keys in missing.items():
                findings.append(
                    Finding(
                        "i18n",
                        Severity.WARNING,
                        change.path,
                        f"New strings without a {lang} translation: {', '.join(keys[:10])}.",
                        hint="Translate them, or mark them as not translatable.",
                    )
                )
        match = re.match(
            r"(?P<dir>(?:.*/)?)(?P<lang>[\w-]+)\.lproj/(?P<file>[^/]+\.strings)$", change.path
        )
        if match and change.path.endswith(".strings") and match["lang"] in ("en", "Base"):
            added = {m.group(1) for _, t in change.added if (m := STRINGS_KEY.match(t))}
            if not added:
                continue
            prefix, table = match["dir"], match["file"]
            others = sorted(
                {
                    p.split("/")[-2]
                    for p in ctx.base_files
                    if p.startswith(prefix)
                    and p.endswith(f".lproj/{table}")
                    and p.count("/") == change.path.count("/")
                }
                - {"en.lproj", "Base.lproj"}
            )
            for folder in others:
                path = f"{prefix}{folder}/{table}"
                text = _text_at_head(ctx, path)
                lacking = sorted(k for k in added if f'"{k}"' not in text)
                if lacking:
                    findings.append(
                        Finding(
                            "i18n",
                            Severity.WARNING,
                            path,
                            f"Missing translations: {', '.join(lacking[:10])}.",
                        )
                    )
    return findings


def _text_at_head(ctx: DiffContext, path: str) -> str:
    for change in ctx.changes:
        if change.path == path:
            return change.new_text or ""
    return ctx.base_text(path) or ""


CONFLICT = re.compile(r"^(?:<{7}|>{7}|={7})(?:\s|$)", re.M)


def project_file(ctx: DiffContext) -> list[Finding]:
    """A changed Xcode project file must still open."""
    findings: list[Finding] = []
    for change in ctx.changes:
        if not change.path.endswith(".pbxproj") or change.status == "D":
            continue
        text = change.new_text or ""
        problem = "it has merge conflict markers" if CONFLICT.search(text) else ""
        if not problem:
            try:
                plist.parse(text)
            except plist.ParseError as exc:
                problem = f"it no longer parses ({exc})"
        if problem:
            findings.append(
                Finding(
                    "xcode-project",
                    Severity.CRITICAL,
                    change.path,
                    f"The Xcode project file is broken: {problem}. Xcode cannot open it.",
                    hint="Restore it (mobile-harness task rollback) or fix it in Xcode.",
                )
            )
        else:
            findings.append(
                Finding(
                    "xcode-project",
                    Severity.WARNING,
                    change.path,
                    "The Xcode project file changed (targets, files or build settings). "
                    "Look at it before you commit.",
                )
            )
    return findings


def target_membership(ctx: DiffContext, project: IosProject | None) -> list[Finding]:
    """A new source file that no target builds. Agents never edit project.pbxproj, so in a
    project with classic groups the user adds the file in Xcode."""
    if project is None or project.generator:
        return []
    findings: list[Finding] = []
    for change in ctx.changes:
        if change.status != "A" or not change.path.endswith(CODE_SUFFIXES):
            continue
        if project.package_for(change.path) is not None or project.owners(change.path):
            continue
        folder = change.path.rsplit("/", 1)[0] if "/" in change.path else ""
        siblings = [
            p
            for p in ctx.base_files
            if p.rsplit("/", 1)[0] == folder and p.endswith(CODE_SUFFIXES) and p != change.path
        ]
        targets = sorted({t for p in siblings for t in project.owners(p)})
        if not targets:
            continue
        findings.append(
            Finding(
                "xcode-project",
                Severity.CRITICAL,
                change.path,
                f"No target builds this new file (the files next to it are in "
                f"{', '.join(targets)}). Agents never edit project.pbxproj.",
                hint="Put the code in an existing file of the target, or list the file in "
                "could_not so the user adds it to the target in Xcode.",
            )
        )
    return findings
