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
from .. import kmp
from ..results import CheckResult, Problem
from .project import AndroidProject, Module, is_locale_qualifier, variant_task_name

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
    r"Task '(?P<task>[\w:.-]+)' not found(?: in project '(?P<project>:[\w:.-]*)')?|"
    r"Cannot locate tasks that match '(?P<match>[\w:.-]+)'"
)
ENVIRONMENT = re.compile(
    r"SDK location not found|Unsupported class file major version|requires Java \d+|"
    r"Could not resolve all (?:files|dependencies)|Could not GET|Could not HEAD|"
    r"Unable to find a matching variant|Gradle could not start your build|"
    r"No space left on device|Unable to tunnel through proxy",
)
# A Gradle plugin that cannot be downloaded: the network, unless the change edited the build.
PLUGIN_MISSING = re.compile(r"Plugin \[id: '[^']+'.*\] was not found in any of the following")
BUILD_FILES = (".gradle", ".gradle.kts", "libs.versions.toml", "gradle-wrapper.properties")


@dataclass
class CheckPlan:
    compile: list[str] = field(default_factory=list)
    test: list[str] = field(default_factory=list)
    lint: list[str] = field(default_factory=list)
    style: list[str] = field(default_factory=list)  # ktlint, detekt, Spotless...
    why: dict[str, str] = field(default_factory=dict)
    changed_files: list[str] = field(default_factory=list)
    guessed: list[str] = field(default_factory=list)  # KMP task names Gradle may not know
    not_built: list[str] = field(default_factory=list)  # report lines: targets not built here

    @property
    def tasks(self) -> list[str]:
        return [*self.compile, *self.test, *self.lint, *self.style]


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
        return f"{module.path}:compileCommonMainKotlinMetadata"  # targets unknown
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
    build_logic = any(project.is_shared_build_file(path) for path in changed_files)
    changed: set[str] = set()
    for path in changed_files:
        module = project.module_for(path)
        if module is not None:
            changed.add(module.path)
        for applying in project.modules_applying(path):
            changed.add(applying.path)
    if build_logic:
        changed = set(project.modules)
        plan.why.update({m: "build setup changed" for m in changed})
    else:
        plan.why.update({m: "changed" for m in changed})
    dependents = project.dependents(changed)
    plan.why.update({m: "depends on a changed module" for m in dependents if m not in plan.why})
    host = kmp.Host.here()
    source_sets = kmp_source_sets(project, changed_files)
    families: set[str] = set()
    not_built: dict[str, list[kmp.Target]] = {}
    for path in sorted(changed, key=lambda m: m not in source_sets):  # KMP changes first
        module = project.modules[path]
        if not module.kmp_targets:
            continue
        sets = source_sets.get(path) if not build_logic else None
        found = kmp.plan_module(
            path,
            module.kmp_targets,
            sets or {"commonMain"},
            _module_variant(module, variant),
            host,
            tests=tests,
        )
        families |= found.families
        _add_kmp(plan, found, not_built, path)
    plain = {p for p in changed if not project.modules[p].kmp_targets}
    plain_dependents = project.dependents(plain) if plain else set()
    jvm_reached = not families or bool(families & {"android", "jvm"})
    for path in sorted(changed | dependents):
        module = project.modules[path]
        apple_only = path not in changed and path not in plain_dependents and not jvm_reached
        if apple_only and not module.kmp_targets:
            continue  # only Apple or web code of a shared module changed
        if module.kmp_targets:
            if path in changed:
                continue
            found = kmp.plan_module(
                path,
                module.kmp_targets,
                None,
                _module_variant(module, variant),
                host,
                families=None if path in plain_dependents else (families or None),
            )
            _add_kmp(plan, found, not_built, path)
            continue
        if task := _compile_task(module, variant):
            plan.compile.append(task)
        if path in changed and tests and (task := _test_task(module, variant)):
            plan.test.append(task)
        if path in changed and lint and module.is_android:
            plan.lint.append(f"{path}:lint{_module_variant(module, variant)}")
    for path in sorted(changed):
        module = project.modules[path]
        legacy = any(t.kind == "androidTarget" for t in module.kmp_targets)
        if lint and legacy and module.is_android:
            plan.lint.append(f"{path}:lint{_module_variant(module, variant)}")
    plan.not_built = kmp.not_built_note(not_built)
    if style:
        from . import gates

        code_changed = any(path.endswith(gates.CODE_SUFFIXES) for path in changed_files)
        plan.style = gates.style_tasks(gates.find(project), changed, code_changed)
    return plan


def _add_kmp(
    plan: CheckPlan, found: kmp.ModulePlan, not_built: dict[str, list[kmp.Target]], path: str
) -> None:
    plan.compile += [t for t in found.compile if t not in plan.compile]
    plan.test += [t for t in found.test if t not in plan.test]
    plan.guessed += [t for t in (*found.compile, *found.test) if t not in plan.guessed]
    if found.not_built:
        not_built[path] = found.not_built


def _module_folder(project: AndroidProject, module: Module) -> str:
    try:
        relative = module.dir.resolve().relative_to(project.root.resolve()).as_posix()
    except ValueError:
        return module.dir.as_posix()
    return "" if relative == "." else relative


def kmp_source_sets(project: AndroidProject, changed_files: list[str]) -> dict[str, set[str]]:
    """The changed source sets of each KMP module. A file outside `src/` (the build file)
    counts as commonMain: every target."""
    found: dict[str, set[str]] = {}
    for path in changed_files:
        module = project.module_for(path)
        if module is None or not module.kmp_targets:
            continue
        name = kmp.source_set_of(_module_folder(project, module), path) or "commonMain"
        found.setdefault(module.path, set()).add(name)
    return found


def kmp_modules(project: AndroidProject) -> dict[str, tuple[Path, list[kmp.Target]]]:
    """Each KMP module's folder (relative), absolute folder and targets, for detectors."""
    return {
        _module_folder(project, module): (module.dir, module.kmp_targets)
        for module in project.modules.values()
        if module.kmp_targets
    }


def changes_reach_apple(project: AndroidProject, changed_files: list[str]) -> bool:
    """Whether a change in shared Kotlin code reaches an Apple target (so the Xcode app,
    which builds the shared framework, must build again)."""
    for path, sets in kmp_source_sets(project, changed_files).items():
        targets = project.modules[path].kmp_targets
        if any(t.family == "apple" for name in sets for t in kmp.reaches(name, targets)):
            return True
    return False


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
        elif PLUGIN_MISSING.search(line):
            problem = Problem("plugin", line[:300])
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


def _missing_name(match: re.Match[str]) -> str:
    if match["match"]:
        return match["match"]
    if match["project"] and ":" not in match["task"]:
        return f"{match['project'].rstrip(':')}:{match['task']}"
    return match["task"]


def _named(task: str, missing: set[str]) -> bool:
    """Whether Gradle's "Task 'x' not found" names this task: its full path, or only its
    name when Gradle did not say which project."""
    if task in missing:
        return True
    return task.rsplit(":", 1)[-1] in {m for m in missing if ":" not in m}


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
    notes: list[str] = list(plan.not_built)
    result = gradle(root, plan.tasks, timeout_s, wait_for_lock_s)
    output = result.stdout + "\n" + result.stderr
    skipped: list[str] = []
    droppable = set(plan.style) | set(plan.guessed)
    while droppable and not result.ok:
        # Gradle names one unknown task and runs nothing: drop it and run again.
        missing = {_missing_name(m) for m in MISSING_TASK.finditer(output)}
        unknown = [t for t in plan.tasks if t in droppable and _named(t, missing)]
        if not unknown:
            break
        skipped += unknown
        droppable -= set(unknown)
        plan.compile = [t for t in plan.compile if t not in unknown]
        plan.test = [t for t in plan.test if t not in unknown]
        plan.style = [t for t in plan.style if t not in unknown]
        if not plan.tasks:
            break
        result = gradle(root, plan.tasks, timeout_s, wait_for_lock_s)
        output = result.stdout + "\n" + result.stderr
    style = [t for t in skipped if t not in plan.guessed]
    if style:
        notes.append(f"Skipped code-style tasks Gradle does not know: {', '.join(style)}.")
    guessed = [t for t in skipped if t in plan.guessed]
    if guessed:
        notes.append(
            f"Skipped Kotlin Multiplatform tasks Gradle does not know: {', '.join(guessed)}."
        )
    if not plan.tasks:
        return CheckResult("SKIPPED", plan, [], result.duration_s, notes=notes)
    problems = parse_output(output, root)
    build_changed = any(f.endswith(BUILD_FILES) for f in plan.changed_files)
    for problem in problems:
        if problem.kind == "plugin":
            # The change did not touch the build, so the plugin did resolve before: no network.
            problem.kind = "compile" if build_changed else "environment"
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


STRING_NAME = re.compile(r"<(?:string|plurals|string-array)\s+[^>]*\bname=\"([^\"]+)\"")
NON_TRANSLATABLE = re.compile(r"\btranslatable\s*=\s*[\"']false[\"']")
VALUES_RES_PATH = re.compile(
    r"^(?P<res>(?:.+/)?res(?:[-_][^/]+)?(?:/[^/]+)*)/values/(?P<file>[^/]+\.xml)$"
)


def strings_parity(ctx: DiffContext) -> list[Finding]:
    """New strings must exist in every translation the module already has (e.g. Arabic)."""
    findings: list[Finding] = []
    for change in ctx.changes:
        match = VALUES_RES_PATH.match(change.path)
        if not match or change.status == "D":
            continue
        added = [
            m.group(1)
            for _, t in change.added
            if not NON_TRANSLATABLE.search(t) and (m := STRING_NAME.search(t))
        ]
        if not added:
            continue
        res, file_name = match["res"], match["file"]
        locales = sorted(
            {
                folder
                for path in ctx.base_files
                if path.startswith(f"{res}/values-")
                and path.endswith(f"/{file_name}")
                and len(path.split("/")) == len(change.path.split("/"))
                and is_locale_qualifier((folder := path.split("/")[-2]).removeprefix("values-"))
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
