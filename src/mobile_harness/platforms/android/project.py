"""Read an Android Gradle project: modules, plugins, flavors and module dependencies.

This reads build files as text; it never runs Gradle, so it is instant and safe.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .. import kmp

INCLUDE = re.compile(r"include\s*\(?([^)\n]+)\)?")
QUOTED = re.compile(r"[\"']([^\"']+)[\"']")
PROJECT_DIR = re.compile(
    r"project\(\s*[\"'](:[^\"']+)[\"']\s*\)\.projectDir\s*=\s*(?:file\(|new File\(\w+,\s*)?"
    r"[\"']([^\"']+)[\"']"
)
PROJECT_DEP = re.compile(r"project\(\s*(?:path\s*[:=]\s*)?[\"'](:[^\"']+)[\"']")
ACCESSOR_DEP = re.compile(r"\bprojects\.([\w.]+)")
FLAVOR_BLOCK = re.compile(r"productFlavors\s*\{", re.M)
FLAVOR_NAME = re.compile(r"(?:create|register|maybeCreate)\(\s*\"(\w+)\"\s*\)|^\s*(\w+)\s*\{", re.M)
NAMESPACE = re.compile(r"namespace\s*=?\s*[\"']([\w.]+)[\"']")


@dataclass
class Module:
    path: str  # Gradle path, e.g. ":core:data"
    dir: Path
    build_file: Path | None
    plugins: set[str] = field(default_factory=set)  # application, library, kotlin, jvm, kmp...
    depends_on: set[str] = field(default_factory=set)
    flavors: list[str] = field(default_factory=list)
    namespace: str | None = None
    kmp_targets: list[kmp.Target] = field(default_factory=list)  # Kotlin Multiplatform only

    @property
    def is_android(self) -> bool:
        return bool({"application", "library"} & self.plugins)

    @property
    def is_app(self) -> bool:
        return "application" in self.plugins

    @property
    def has_kotlin(self) -> bool:
        return bool({"kotlin", "kmp"} & self.plugins)


@dataclass
class AndroidProject:
    root: Path
    modules: dict[str, Module]
    settings_file: Path | None
    uses: set[str] = field(default_factory=set)  # compose, hilt, koin, room, ksp, kapt...

    def module_for(self, rel_path: str) -> Module | None:
        """The module that owns a file (longest folder match)."""
        absolute = (self.root / rel_path).resolve()
        best: Module | None = None
        for module in self.modules.values():
            folder = module.dir.resolve()
            owns = folder == absolute or folder in absolute.parents
            if owns and (best is None or len(folder.parts) > len(best.dir.resolve().parts)):
                best = module
        return best

    def dependents(self, paths: set[str]) -> set[str]:
        """Every module that depends on any of `paths`, directly or not."""
        result: set[str] = set()
        frontier = set(paths)
        while frontier:
            found = {m.path for m in self.modules.values() if m.depends_on & frontier} - result
            found -= paths
            result |= found
            frontier = found
        return result


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"(^|\s)//[^\n]*", r"\1", text)


def shared_build_text(root: Path) -> str:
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


def _plugins(text: str) -> set[str]:
    found = set()
    checks = {
        "application": r"com\.android\.application|android\.application\b|androidApplication",
        "library": r"com\.android\.library|android\.library\b|androidLibrary",
        "kotlin": r"kotlin\(\s*\"android\"\s*\)|org\.jetbrains\.kotlin\.android|kotlin-android|"
        r"kotlin\.android|kotlinAndroid|kotlin\(\s*\"jvm\"\s*\)|org\.jetbrains\.kotlin\.jvm",
        "kmp": r"kotlin\(\s*\"multiplatform\"\s*\)|kotlin\.multiplatform|kotlinMultiplatform",
        "jvm": r"java-library|kotlin\(\s*\"jvm\"\s*\)|org\.jetbrains\.kotlin\.jvm|`java-library`",
        "compose": r"kotlin\.plugin\.compose|plugins\.(?:kotlin\.)?compose\b|compose\.compiler|"
        r"org\.jetbrains\.compose|"
        r"buildFeatures\s*\{[^}]*compose\s*=?\s*true",
        "hilt": r"dagger\.hilt\.android\.plugin|com\.google\.dagger\.hilt|hilt\.android|\bhilt\b",
        "ksp": r"com\.google\.devtools\.ksp|\bksp\b",
        "kapt": r"kotlin-kapt|kotlin\(\s*\"kapt\"\s*\)|\bkapt\b",
        "room": r"androidx\.room",
        "koin": r"io\.insert-koin|\bkoin\b",
    }
    for name, pattern in checks.items():
        if re.search(pattern, text):
            found.add(name)
    if "kmp" in found:
        found.add("kotlin")
    return found


def _flavors(text: str) -> list[str]:
    match = FLAVOR_BLOCK.search(text)
    if not match:
        return []
    depth, index = 1, match.end()
    while index < len(text) and depth:
        depth += {"{": 1, "}": -1}.get(text[index], 0)
        index += 1
    block = text[match.end() : index - 1]
    names = []
    for created, plain in FLAVOR_NAME.findall(block):
        name = created or plain
        if (
            name
            and name not in ("all", "configureEach", "getByName", "named")
            and name not in names
        ):
            names.append(name)
    return names


def _accessor_to_path(accessor: str) -> str:
    parts = accessor.split(".")
    return ":" + ":".join(re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", p).lower() for p in parts)


def load(root: Path) -> AndroidProject | None:
    settings = next(
        (
            root / name
            for name in ("settings.gradle.kts", "settings.gradle")
            if (root / name).exists()
        ),
        None,
    )
    if settings is None:
        return None
    text = _strip_comments(_read(settings))
    paths: list[str] = []
    for match in INCLUDE.finditer(text):
        for name in QUOTED.findall(match.group(1)):
            path = name if name.startswith(":") else f":{name}"
            if path not in paths:
                paths.append(path)
    custom_dirs = {path: root / folder for path, folder in PROJECT_DIR.findall(text)}
    modules: dict[str, Module] = {}
    accessor_names: dict[str, str] = {}
    build_texts: dict[str, str] = {}
    for path in paths:
        folder = custom_dirs.get(path, root / path.strip(":").replace(":", "/"))
        build = next(
            (folder / n for n in ("build.gradle.kts", "build.gradle") if (folder / n).exists()),
            None,
        )
        build_text = _strip_comments(_read(build)) if build else ""
        build_texts[path] = build_text
        module = Module(path, folder, build, _plugins(build_text), flavors=_flavors(build_text))
        module.depends_on = set(PROJECT_DEP.findall(build_text))
        for accessor in ACCESSOR_DEP.findall(build_text):
            module.depends_on.add(_accessor_to_path(accessor))
        if match := NAMESPACE.search(build_text):
            module.namespace = match.group(1)
        modules[path] = module
        accessor_names[_accessor_to_path(path.strip(":").replace(":", "."))] = path
    for module in modules.values():
        module.depends_on = {accessor_names.get(dep, dep) for dep in module.depends_on} & set(
            modules
        )
    _kmp_targets(root, modules, build_texts)
    uses: set[str] = set()
    for module in modules.values():
        uses |= module.plugins & {"compose", "hilt", "ksp", "kapt", "room", "koin", "kmp"}
    catalog = _read(root / "gradle" / "libs.versions.toml")
    uses |= {name for name in ("compose", "hilt", "room", "koin") if name in catalog.lower()}
    return AndroidProject(root, modules, settings, uses)


def _kmp_targets(root: Path, modules: dict[str, Module], texts: dict[str, str]) -> None:
    """Each Kotlin Multiplatform module's targets: from its build file, else (a convention
    plugin applies them) from its source set folders."""
    shared: str | None = None
    for module in modules.values():
        if "kmp" not in module.plugins and (module.dir / "src" / "commonMain").is_dir():
            module.plugins |= {"kmp", "kotlin"}  # applied by a convention plugin
        if "kmp" not in module.plugins:
            continue
        text = texts.get(module.path, "")
        library = kmp.is_android_library(text)
        module.kmp_targets = kmp.targets(text, library)
        if not [t for t in module.kmp_targets if t.family != "android"]:
            if shared is None:
                shared = shared_build_text(root)
            library = library or kmp.is_android_library(shared)
            found = kmp.targets_from_folders(module.dir, library)
            known = {t.name for t in module.kmp_targets}
            module.kmp_targets += [t for t in found if t.name not in known]


def variant_task_name(variant: str) -> str:
    """'freeDebug' -> 'FreeDebug', 'debug' -> 'Debug'."""
    return variant[:1].upper() + variant[1:]
