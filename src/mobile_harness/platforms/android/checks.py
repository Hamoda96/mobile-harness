"""Zero-token Android gates: compile, unit tests and lint for the modules a change
touches (and compile for the modules that depend on them), run by the harness."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from ... import proc
from ...core.locks import file_lock
from ...detectors.base import DiffContext, Finding, Severity
from ...paths import global_state_dir
from .project import AndroidProject, Module, variant_task_name

ROOT_BUILD_FILES = (
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
    "gradle.properties",
)
_PATH = r"(?:[A-Za-z]:)?[^\s:][^:]*?"  # an optional Windows drive, then no more colons
KOTLIN_ERROR = re.compile(
    r"^e: (?:file://)?(?:/(?=[A-Za-z]:))?(?P<file>" + _PATH + r"\.(?:kt|kts|java))"
    r":(?:\s*\()?(?P<line>\d+)[:,]\s*(?P<col>\d+)\)?:?\s*(?P<msg>.+)$"
)
JAVA_ERROR = re.compile(r"^(?P<file>" + _PATH + r"\.java):(?P<line>\d+): error: (?P<msg>.+)$")
LINT_ERROR = re.compile(r"^(?P<file>" + _PATH + r"):(?P<line>\d+): Error: (?P<msg>.+)$")
TEST_FAILED = re.compile(r"^(?P<test>[\w.$]+ > .+) FAILED$")
TASK_FAILED = re.compile(r"^> Task (?P<task>\S+) FAILED$")
# ktlint, detekt and kotlinter: `path:line:col[:] message`, with an optional prefix.
STYLE_ERROR = re.compile(
    r"^(?:Lint error > )?(?:file://)?(?:/(?=[A-Za-z]:))?(?P<file>" + _PATH + r"\.(?:kt|kts|java))"
    r":(?P<line>\d+):(?P<col>\d+):?\s+(?P<msg>.+)$"
)
SPOTLESS_HEADER = re.compile(r"had format violations", re.I)
MISSING_TASK = re.compile(
    r"Task '(?P<task>[\w:.-]+)' not found|Cannot locate tasks that match '(?P<match>[\w:.-]+)'"
)
ENVIRONMENT = re.compile(
    r"SDK location not found|Unsupported class file major version|requires Java \d+|"
    r"Could not resolve all (?:files|dependencies)|Could not GET|Could not HEAD|"
    r"Unable to find a matching variant|Gradle could not start your build|"
    r"No space left on device|Unable to tunnel through proxy",
)


@dataclass
class CheckPlan:
    compile: list[str] = field(default_factory=list)
    test: list[str] = field(default_factory=list)
    lint: list[str] = field(default_factory=list)
    style: list[str] = field(default_factory=list)  # ktlint, detekt, Spotless...
    why: dict[str, str] = field(default_factory=dict)
    changed_files: list[str] = field(default_factory=list)

    @property
    def tasks(self) -> list[str]:
        return [*self.compile, *self.test, *self.lint, *self.style]


@dataclass
class Problem:
    kind: str  # compile | test | lint | style | task | environment | crash
    message: str
    file: str | None = None
    line: int | None = None

    def short(self) -> str:
        where = f"{self.file}:{self.line} " if self.file and self.line else ""
        return f"[{self.kind}] {where}{self.message}".strip()


@dataclass
class CheckResult:
    status: str  # PASS | FAIL | ENVIRONMENT | SKIPPED
    plan: CheckPlan
    problems: list[Problem]
    duration_s: float
    output_tail: str = ""
    notes: list[str] = field(default_factory=list)  # reported, never sent back to agents

    def summary(self, limit: int = 20) -> str:
        if self.status == "PASS":
            lines = [f"All checks passed ({len(self.plan.tasks)} Gradle tasks)."]
        elif self.status == "SKIPPED":
            lines = ["Nothing to check."]
        else:
            lines = [f"Checks: {self.status}. {len(self.problems)} problem(s)."]
            lines += [f"- {p.short()}" for p in self.problems[:limit]]
            if len(self.problems) > limit:
                lines.append(f"- ... and {len(self.problems) - limit} more")
        lines += [f"Note: {note}" for note in self.notes]
        return "\n".join(lines)


def split_variant(variant: str) -> tuple[str, str]:
    """'freeStagingDebug' -> ('freeStaging', 'Debug'); 'debug' -> ('', 'Debug')."""
    match = re.match(r"^(?P<flavor>.*?)(?P<type>[A-Z][a-z0-9]*)?$", variant)
    if match and match.group("type") and match.group("flavor"):
        return match.group("flavor"), match.group("type")
    return "", variant_task_name(variant)


def _module_variant(module: Module, variant: str) -> str:
    flavor, build_type = split_variant(variant)
    return variant_task_name(variant) if flavor and module.flavors else build_type


def _compile_task(module: Module, variant: str) -> str | None:
    if "kmp" in module.plugins:
        return f"{module.path}:compileKotlinMetadata"
    if module.is_android:
        kind = "Kotlin" if module.has_kotlin else "JavaWithJavac"
        return f"{module.path}:compile{_module_variant(module, variant)}{kind}"
    if "jvm" in module.plugins or module.has_kotlin:
        return f"{module.path}:compileKotlin" if module.has_kotlin else f"{module.path}:compileJava"
    return None


def _test_task(module: Module, variant: str) -> str | None:
    if module.is_android:
        return f"{module.path}:test{_module_variant(module, variant)}UnitTest"
    if "jvm" in module.plugins:
        return f"{module.path}:test"
    if "kmp" in module.plugins:
        return f"{module.path}:allTests"
    return None


def plan_checks(
    project: AndroidProject,
    changed_files: list[str],
    variant: str = "debug",
    *,
    tests: bool = True,
    lint: bool = True,
    style: bool = True,
) -> CheckPlan:
    plan = CheckPlan(changed_files=list(changed_files))
    build_logic = any(
        path in ROOT_BUILD_FILES or path.startswith(("buildSrc/", "build-logic/", "gradle/"))
        for path in changed_files
    )
    changed: set[str] = set()
    for path in changed_files:
        module = project.module_for(path)
        if module is not None:
            changed.add(module.path)
    if build_logic:
        changed = set(project.modules)
        plan.why.update({m: "build setup changed" for m in changed})
    else:
        plan.why.update({m: "changed" for m in changed})
    dependents = project.dependents(changed)
    plan.why.update({m: "depends on a changed module" for m in dependents if m not in plan.why})
    for path in sorted(changed | dependents):
        module = project.modules[path]
        if task := _compile_task(module, variant):
            plan.compile.append(task)
        if path in changed and tests and (task := _test_task(module, variant)):
            plan.test.append(task)
        if path in changed and lint and module.is_android:
            plan.lint.append(f"{path}:lint{_module_variant(module, variant)}")
    if style:
        from . import gates

        code_changed = any(path.endswith(gates.CODE_SUFFIXES) for path in changed_files)
        plan.style = gates.style_tasks(gates.find(project), changed, code_changed)
    return plan


def parse_output(text: str, root: Path) -> list[Problem]:
    problems: list[Problem] = []
    seen: set[str] = set()
    root_text = str(root.resolve()).replace("\\", "/")

    def relative(path: str) -> str:
        path = path.replace("\\", "/")
        inside = path.lower().startswith(root_text.lower() + "/")  # drive letters vary in case
        return path[len(root_text) + 1 :] if inside else path

    spotless = False
    for raw in text.splitlines():
        line = raw.strip()
        problem = None
        if SPOTLESS_HEADER.search(line):
            spotless = True
            continue
        if spotless:
            if line.endswith((".kt", ".kts", ".java", ".xml", ".gradle")) and " " not in line:
                problem = Problem("style", "not formatted (Spotless)", relative(line))
            elif line.startswith(("Run '", "> Run", "* Try")):
                spotless = False
        if problem is not None:
            pass
        elif (match := KOTLIN_ERROR.match(line)) or (match := JAVA_ERROR.match(line)):
            problem = Problem("compile", match["msg"], relative(match["file"]), int(match["line"]))
        elif match := LINT_ERROR.match(line):
            problem = Problem("lint", match["msg"], relative(match["file"]), int(match["line"]))
        elif match := STYLE_ERROR.match(line):
            problem = Problem("style", match["msg"], relative(match["file"]), int(match["line"]))
        elif match := TEST_FAILED.match(line):
            problem = Problem("test", f"{match['test']} failed")
        elif match := ENVIRONMENT.search(line):
            problem = Problem("environment", line[:300])
        elif match := TASK_FAILED.match(line):
            problem = Problem("task", f"{match['task']} failed")
        if problem and problem.short() not in seen:
            seen.add(problem.short())
            problems.append(problem)
    # Task lines only matter when nothing more precise explains the failure.
    precise = [p for p in problems if p.kind != "task"]
    return precise or problems


def gradle(
    root: Path,
    tasks: list[str],
    timeout_s: float,
    wait_for_lock_s: float,
    env: dict[str, str] | None = None,
) -> proc.Result:
    """Run Gradle tasks under the machine-wide build lock (one build at a time)."""
    wrapper = root / ("gradlew.bat" if sys.platform == "win32" else "gradlew")
    argv = [str(wrapper), "--console=plain", "--continue", *tasks]
    lock = global_state_dir() / "locks" / "build.lock"
    with file_lock(lock, f"Gradle build in {root.name}", timeout_s=wait_for_lock_s, poll_s=2):
        return proc.run(argv, cwd=root, timeout=timeout_s, env=env)


def failed_tasks(output: str) -> list[str]:
    """The tasks Gradle reported as FAILED, in order."""
    return [m["task"] for line in output.splitlines() if (m := TASK_FAILED.match(line.strip()))]


def _is_style_task(task: str) -> bool:
    return task.rsplit(":", 1)[-1].startswith(("ktlint", "detekt", "spotless", "lintKotlin"))


def _is_lint_task(task: str) -> bool:
    name = task.rsplit(":", 1)[-1]
    return name.startswith("lint") and not name.startswith("lintKotlin")


def _in_change(problem: Problem, changed: list[str]) -> bool:
    if not problem.file:
        return True
    file = problem.file.replace("\\", "/")
    return any(path == file or path.endswith("/" + file) for path in changed)


def run_checks(
    root: Path,
    plan: CheckPlan,
    *,
    timeout_s: float = 20 * 60,
    wait_for_lock_s: float = 30 * 60,
) -> CheckResult:
    if not plan.tasks:
        return CheckResult("SKIPPED", plan, [], 0.0)
    notes: list[str] = []
    result = gradle(root, plan.tasks, timeout_s, wait_for_lock_s)
    output = result.stdout + "\n" + result.stderr
    skipped: list[str] = []
    while plan.style and not result.ok:
        # Gradle names one unknown task and runs nothing: drop it and run again.
        missing = {
            (m["task"] or m["match"]).rsplit(":", 1)[-1] for m in MISSING_TASK.finditer(output)
        }
        unknown = [t for t in plan.style if t.rsplit(":", 1)[-1] in missing]
        if not unknown:
            break
        skipped += unknown
        plan.style = [t for t in plan.style if t not in unknown]
        result = gradle(root, plan.tasks, timeout_s, wait_for_lock_s)
        output = result.stdout + "\n" + result.stderr
    if skipped:
        notes.append(f"Skipped code-style tasks Gradle does not know: {', '.join(skipped)}.")
    problems = parse_output(output, root)
    failed = failed_tasks(output)
    if not any(_is_style_task(t) for t in failed):
        problems = [p for p in problems if p.kind != "style"]  # reported, but not enforced
    untouched = [
        p for p in problems if p.kind in ("style", "lint") and not _in_change(p, plan.changed_files)
    ]
    if untouched:
        kinds = " and ".join(sorted({p.kind for p in untouched}))
        notes.append(
            f"{len(untouched)} {kinds} problem(s) in files this change did not touch "
            f"(for example {untouched[0].short()}). Not sent to the agents."
        )
        problems = [p for p in problems if p not in untouched]
    explained = all(_is_style_task(t) or _is_lint_task(t) for t in failed)
    if result.timed_out:
        problems.insert(
            0, Problem("environment", f"Gradle did not finish in {timeout_s // 60:.0f} min.")
        )
        status = "ENVIRONMENT"
    elif result.ok:
        status = "PASS"
    elif problems and all(p.kind == "environment" for p in problems):
        status = "ENVIRONMENT"
    elif not problems and untouched and failed and explained:
        status = "PASS"  # only old problems in untouched files failed the style or lint tasks
    else:
        status = "FAIL"
    if status == "PASS":
        problems = []
    elif status == "FAIL" and not problems:
        problems = [
            Problem("task", f"{task} failed")
            for task in failed
            if not (_is_style_task(task) or _is_lint_task(task))
        ] or [Problem("task", "Gradle failed; see the end of its output")]
    tail = "\n".join(output.strip().splitlines()[-40:])
    return CheckResult(status, plan, problems, result.duration_s, tail, notes)


STRING_NAME = re.compile(r"<(?:string|plurals|string-array)\s+name=\"([^\"]+)\"")


def strings_parity(ctx: DiffContext) -> list[Finding]:
    """New strings must exist in every translation the module already has (e.g. Arabic)."""
    findings: list[Finding] = []
    for change in ctx.changes:
        match = re.match(r"(?P<res>.*/res)/values/(?P<file>[^/]+\.xml)$", change.path)
        if not match or change.status == "D":
            continue
        added = [n for _, t in change.added if (m := STRING_NAME.search(t)) for n in [m.group(1)]]
        if not added:
            continue
        res, file_name = match["res"], match["file"]
        locales = sorted(
            {
                path.split("/")[-2]
                for path in ctx.base_files
                if path.startswith(f"{res}/values-") and path.endswith(f"/{file_name}")
            }
        )
        for locale in locales:
            translated_path = f"{res}/{locale}/{file_name}"
            new_text = _text_at_head(ctx, translated_path)
            missing = [name for name in added if f'name="{name}"' not in new_text]
            if missing:
                findings.append(
                    Finding(
                        "i18n",
                        Severity.WARNING,
                        translated_path,
                        f"Missing translations: {', '.join(missing[:10])}.",
                        hint='Add them, or mark them translatable="false".',
                    )
                )
    return findings


def _text_at_head(ctx: DiffContext, path: str) -> str:
    for change in ctx.changes:
        if change.path == path:
            return change.new_text or ""
    return ctx.base_text(path) or ""
