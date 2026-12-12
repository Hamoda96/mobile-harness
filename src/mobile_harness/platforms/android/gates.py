"""The project's own code-style and screenshot tools, found in its Gradle files.

- Code style: ktlint, kotlinter, detekt and Spotless. They run on the modules a change
  touches. Only problems in the files the change touched count: old problems elsewhere
  are reported but never sent back to the Implementer.
- Screenshot tests: Roborazzi, Paparazzi and Compose Preview Screenshot Testing. They run
  in verify mode after the other checks pass. A difference is shown to you and to QA, never
  "fixed" by re-recording: an intended UI change looks exactly like a regression.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .project import AndroidProject, Module, _read, _strip_comments


@dataclass(frozen=True)
class Tool:
    name: str
    pattern: re.Pattern[str]
    task: str  # may contain {variant}
    output: str = ""  # where the tool writes its diff images, relative to the module


STYLE_TOOLS = (
    Tool(
        "ktlint",
        re.compile(r"org\.jlleitschuh\.gradle\.ktlint|plugins\.[\w.]*ktlint\b"),
        "ktlintCheck",
    ),
    Tool(
        "kotlinter",
        re.compile(r"org\.jmailen\.kotlinter|plugins\.[\w.]*kotlinter\b"),
        "lintKotlin",
    ),
    Tool(
        "detekt",
        re.compile(r"io\.gitlab\.arturbosch\.detekt|\bdev\.detekt\b|plugins\.[\w.]*detekt\b"),
        "detekt",
    ),
    Tool(
        "Spotless",
        re.compile(r"com\.diffplug\.spotless|plugins\.[\w.]*spotless\b"),
        "spotlessCheck",
    ),
)
SCREENSHOT_TOOLS = (
    Tool(
        "Roborazzi",
        re.compile(r"io\.github\.takahirom\.roborazzi|plugins\.[\w.]*roborazzi\b"),
        "verifyRoborazzi{variant}",
        "build/outputs/roborazzi",
    ),
    Tool(
        "Paparazzi",
        re.compile(r"app\.cash\.paparazzi|plugins\.[\w.]*paparazzi\b"),
        "verifyPaparazzi{variant}",
        "build/paparazzi/failures",
    ),
    Tool(
        "Compose Preview Screenshot Testing",
        re.compile(r"com\.android\.compose\.screenshot|plugins\.[\w.]*screenshot\b"),
        "validate{variant}ScreenshotTest",
        "build/outputs/screenshotTest-results",
    ),
)
CODE_SUFFIXES = (".kt", ".kts", ".java")
UI_SUFFIXES = (".kt", ".java", ".xml", ".png", ".webp", ".jpg", ".ttf", ".otf")


def _applies(tool: Tool, text: str) -> bool:
    """True if the build text applies the tool (a root `apply false` only declares it)."""
    for line in text.splitlines():
        if tool.pattern.search(line) and not re.search(r"apply\s*\(?\s*false", line):
            return True
    return False


def _shared_build_text(root: Path) -> str:
    """The root build file and the convention plugins, which can apply a tool everywhere."""
    parts = [_strip_comments(_read(root / name)) for name in ("build.gradle.kts", "build.gradle")]
    for folder in ("build-logic", "buildSrc"):
        base = root / folder
        if base.is_dir():
            for path in sorted(base.rglob("*")):
                inside = path.relative_to(base).parts[:-1]
                if path.suffix in (".kt", ".kts", ".gradle") and not {"build", ".gradle"} & set(
                    inside
                ):
                    parts.append(_strip_comments(_read(path)))
    return "\n".join(parts)


@dataclass
class Found:
    style: dict[str, list[str]]  # tool -> module paths ([] means: applied to every module)
    screenshots: dict[str, list[str]]  # tool -> module paths

    def names(self) -> list[str]:
        return [*self.style, *self.screenshots]


def find(project: AndroidProject) -> Found:
    shared = _shared_build_text(project.root)
    texts = {
        path: _strip_comments(_read(module.build_file)) if module.build_file else ""
        for path, module in project.modules.items()
    }
    style: dict[str, list[str]] = {}
    for tool in STYLE_TOOLS:
        modules = [path for path, text in texts.items() if _applies(tool, text)]
        if modules:
            style[tool.name] = modules
        elif _applies(tool, shared):
            style[tool.name] = []
    screenshots: dict[str, list[str]] = {}
    for tool in SCREENSHOT_TOOLS:
        modules = [path for path, text in texts.items() if _applies(tool, text)]
        if modules:
            screenshots[tool.name] = modules
    return Found(style, screenshots)


def _variant_part(module: Module, variant: str) -> str:
    from .checks import _module_variant

    return _module_variant(module, variant)


def style_tasks(found: Found, changed_modules: set[str], code_changed: bool) -> list[str]:
    """Style tasks for the changed modules. A tool applied from the root or a convention
    plugin runs as a task selector, in every module that has it."""
    if not code_changed:
        return []
    tasks: list[str] = []
    by_name = {tool.name: tool for tool in STYLE_TOOLS}
    for name, modules in found.style.items():
        tool = by_name[name]
        if not modules:
            tasks.append(tool.task)
        else:
            tasks += [f"{path}:{tool.task}" for path in sorted(changed_modules & set(modules))]
    return tasks


def screenshot_tasks(
    project: AndroidProject, found: Found, modules: set[str], variant: str
) -> dict[str, str]:
    """verify tasks for the given modules -> the folder with their diff images."""
    tasks: dict[str, str] = {}
    by_name = {tool.name: tool for tool in SCREENSHOT_TOOLS}
    for name, owners in found.screenshots.items():
        tool = by_name[name]
        for path in sorted(modules & set(owners)):
            module = project.modules[path]
            task = f"{path}:{tool.task.format(variant=_variant_part(module, variant))}"
            rel = (
                module.dir.relative_to(project.root).as_posix()
                if module.dir != project.root
                else ""
            )
            tasks[task] = f"{rel}/{tool.output}".lstrip("/")
    return tasks


def describe(found: Found) -> list[str]:
    """Plain lines for setup and the understanding file."""
    lines = []
    if found.style:
        lines.append(
            f"Code style: {', '.join(found.style)}. Runs on the changed modules; only "
            "problems in the changed files count."
        )
    if found.screenshots:
        lines.append(
            f"Screenshot tests: {', '.join(found.screenshots)}. Verified after the checks; "
            "differences are shown to you, never re-recorded by agents."
        )
    return lines


@dataclass
class ScreenshotResult:
    status: str  # SAME | DIFFERENT | ERROR | SKIPPED
    folders: list[str]
    message: str


def verify_screenshots(
    root: Path, tasks: dict[str, str], *, timeout_s: float, wait_for_lock_s: float = 30 * 60
) -> ScreenshotResult:
    """Compare the screenshots with the recorded ones. Zero tokens; never re-records."""
    if not tasks:
        return ScreenshotResult("SKIPPED", [], "")
    from .checks import ENVIRONMENT, MISSING_TASK, failed_tasks, gradle

    result = gradle(root, list(tasks), timeout_s, wait_for_lock_s)
    output = result.stdout + "\n" + result.stderr
    if result.timed_out:
        return ScreenshotResult(
            "ERROR", [], f"Screenshot tests did not finish in {timeout_s // 60:.0f} min."
        )
    if result.ok:
        return ScreenshotResult(
            "SAME", [], f"Screenshot tests: no differences ({len(tasks)} task(s))."
        )
    if (match := ENVIRONMENT.search(output)) or (match := MISSING_TASK.search(output)):
        return ScreenshotResult("ERROR", [], f"Screenshot tests could not run: {match.group(0)}")
    failed = {task.rsplit(":", 1)[0] for task in failed_tasks(output)}
    folders = [
        folder for task, folder in tasks.items() if task.rsplit(":", 1)[0] in failed
    ] or sorted(set(tasks.values()))
    where = ", ".join(sorted(failed)) or "the screenshot tests"
    return ScreenshotResult(
        "DIFFERENT",
        folders,
        f"Screenshots differ in {where}. Look at the images in {', '.join(folders)}. "
        "Expected if the UI was meant to change; record new ones only after you have looked.",
    )
