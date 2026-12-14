"""Read an Android Gradle project: modules, plugins, flavors and module dependencies.

This reads build files as text; it never runs Gradle, so it is instant and safe.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from .. import kmp
from ..detect import SKIP_DIRS
from . import gradle

if TYPE_CHECKING:
    from ...sources import Sources

PROJECT_DEP = re.compile(r"\bproject(?:\s*\(\s*(?:path\s*[:=]\s*)?|\s+)[\"'](:[^\"']+)[\"']")
ACCESSOR_DEP = re.compile(r"\bprojects\.([\w.]+)")
FLAVOR_BLOCK = re.compile(r"productFlavors\s*\{", re.M)
FLAVOR_NAME = re.compile(
    r"(?:create|register|maybeCreate)\(\s*[\"'](\w+)[\"']\s*\)|^\s*(\w+)\s*\{", re.M
)
NAMESPACE = re.compile(r"\bnamespace\s*=?\s*[\"']([\w.]+)[\"']")
APPLICATION_ID = re.compile(r"\bapplicationId\s*=?\s*[\"']([\w.]+)[\"']")
LOCALE_QUALIFIER = re.compile(r"^(?:b\+[a-z]{2,3}(?:\+[A-Za-z0-9]+)*|[a-z]{2,3}(?:-r[A-Z]{2})?)$")
NON_LOCALE_QUALIFIERS = frozenset({"car"})
STRINGS_LOCALE_PATH = re.compile(
    r"(?:^|/)res(?:[-_][^/]+)?(?:/[^/]+)*/values-(?P<locale>[^/]+)/"
    r"strings(?:[-_][^/]+)?\.xml$"
)
ANDROID_TEST_RES = re.compile(r"(?:^|/)(?:androidTest|test|unitTest|testFixtures)/")
ROOT_BUILD_FILES = (
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
    "gradle.properties",
)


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
    application_id: str | None = None
    applied_scripts: tuple[Path, ...] = ()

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
    included_builds: tuple[Path, ...] = ()
    settings_files: tuple[Path, ...] = ()
    catalog_files: tuple[Path, ...] = ()
    root_applied_scripts: tuple[Path, ...] = ()
    _effective_texts: dict[str, str] = field(default_factory=dict, repr=False)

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

    def effective_build_text(self, module_path: str) -> str:
        """A module's build file plus its resolved `apply(from=...)` scripts and conventions."""
        if module_path in self._effective_texts:
            return self._effective_texts[module_path]
        module = self.modules.get(module_path)
        if module is None or module.build_file is None:
            return ""
        return _strip_comments(_read(module.build_file))

    def is_shared_build_file(self, rel_path: str) -> bool:
        """Whether editing `rel_path` affects the whole build (root files, included builds,
        applied settings scripts, or version catalogs)."""
        if rel_path in ROOT_BUILD_FILES or rel_path.startswith(
            ("buildSrc/", "build-logic/", "gradle/")
        ):
            return True
        absolute = (self.root / rel_path).resolve()
        for folder in self.included_builds:
            resolved = folder.resolve()
            if absolute == resolved or resolved in absolute.parents:
                return True
        shared_files = (*self.settings_files, *self.catalog_files, *self.root_applied_scripts)
        return any(absolute == path.resolve() for path in shared_files)

    def modules_applying(self, rel_path: str) -> list[Module]:
        """Modules whose build file applies `rel_path` via `apply(from=...)`."""
        absolute = (self.root / rel_path).resolve()
        return [
            module
            for module in self.modules.values()
            if any(absolute == script.resolve() for script in module.applied_scripts)
        ]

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
    return gradle.read_text(path)


def _strip_comments(text: str) -> str:
    return gradle.strip_comments(text)


def _root_build_parts(
    root: Path, catalogs: gradle.CatalogSet
) -> tuple[list[str], tuple[Path, ...]]:
    parts: list[str] = []
    scripts: list[Path] = []
    visited: set[Path] = set()

    def visit(path: Path, *, is_root: bool = False) -> None:
        resolved = path.resolve()
        if resolved in visited or not resolved.is_file():
            return
        visited.add(resolved)
        if not is_root:
            scripts.append(path)
        text = _strip_comments(_read(path))
        parts.append(gradle.expand_catalog_plugins(text, catalogs))
        for raw in gradle.extract_apply_from(text):
            applied = gradle.resolve_script_path(raw, base_dir=path.parent, root=root)
            if applied is not None:
                visit(applied)

    for name in gradle.BUILD_FILES:
        candidate = root / name
        if candidate.is_file():
            visit(candidate, is_root=True)
    return parts, tuple(scripts)


def shared_build_text(
    root: Path,
    included_builds: tuple[Path, ...] | list[Path] | None = None,
    catalogs: gradle.CatalogSet | None = None,
) -> str:
    """The root build file, root applied scripts, and included convention-plugin builds."""
    if included_builds is None or catalogs is None:
        settings = gradle.parse_settings(root)
        if included_builds is None:
            if settings is not None:
                included_builds = tuple(bdir for bdir, _ in settings.included_builds)
            else:
                included_builds = tuple(
                    root / folder
                    for folder in ("build-logic", "buildSrc")
                    if (root / folder).is_dir()
                )
        if catalogs is None:
            catalogs = (
                gradle.load_catalog_set(settings.catalogs)
                if settings is not None
                else gradle.CatalogSet()
            )

    parts, _ = _root_build_parts(root, catalogs)
    for base in included_builds:
        if not base.is_dir():
            continue
        local_decls: dict[str, Path] = {}
        for name in gradle.SETTINGS_FILES:
            sfile = base / name
            if sfile.is_file():
                local_decls.update(
                    gradle.extract_catalog_declarations(_strip_comments(_read(sfile)), base, root)
                )
        local_catalogs = catalogs.merged_with(gradle.load_catalog_set(local_decls))
        for folder, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
            current = Path(folder)
            for name in sorted(files):
                path = current / name
                if path.suffix in (".kt", ".kts", ".gradle", ".groovy", ".java"):
                    text = _strip_comments(_read(path))
                    parts.append(gradle.expand_catalog_plugins(text, local_catalogs))
    return "\n".join(parts)


def _plugins(text: str) -> set[str]:
    active = gradle.strip_apply_false(text)
    found = set()
    checks = {
        "application": r"com\.android\.application|android\.application\b|androidApplication",
        "library": r"com\.android\.library|com\.android\.kotlin\.multiplatform\.library|"
        r"android\.library\b|androidLibrary",
        "kotlin": r"kotlin\(\s*[\"'](?:android|jvm)[\"']\s*\)|org\.jetbrains\.kotlin\.android|"
        r"kotlin-android|kotlin\.android\b|kotlinAndroid|org\.jetbrains\.kotlin\.jvm|"
        r"kotlin\.jvm\b|kotlinJvm",
        "kmp": r"kotlin\(\s*[\"']multiplatform[\"']\s*\)|kotlin\.multiplatform|kotlinMultiplatform",
        "jvm": r"java-library|kotlin\(\s*[\"']jvm[\"']\s*\)|org\.jetbrains\.kotlin\.jvm|"
        r"kotlin\.jvm\b|kotlinJvm|`java-library`",
        "compose": r"kotlin\.plugin\.compose|plugins\.(?:kotlin\.)?compose\b|compose\.compiler|"
        r"org\.jetbrains\.compose|buildFeatures\.compose\s*=\s*true|"
        r"buildFeatures\s*\{[^}]*compose\s*=?\s*true",
        "hilt": r"dagger\.hilt\.android\.plugin|com\.google\.dagger\.hilt|hilt\.android|\bhilt\b",
        "ksp": r"com\.google\.devtools\.ksp|\bksp\b",
        "kapt": r"kotlin-kapt|kotlin\(\s*[\"']kapt[\"']\s*\)|\bkapt\b",
        "room": r"androidx\.room",
        "koin": r"io\.insert-koin|\bkoin\b",
    }
    for name, pattern in checks.items():
        if re.search(pattern, active):
            found.add(name)
    if "kmp" in found:
        found.add("kotlin")
    return found


def _flavors(text: str) -> list[str]:
    names: list[str] = []
    for match in FLAVOR_BLOCK.finditer(text):
        end = gradle.find_balanced(text, match.end() - 1, "{", "}")
        block = text[match.end() : end]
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


def is_locale_qualifier(qualifier: str) -> bool:
    """Whether the suffix of a `values-<qualifier>` folder is a translation locale."""
    return bool(LOCALE_QUALIFIER.match(qualifier)) and qualifier not in NON_LOCALE_QUALIFIERS


def translation_locales(root: Path, sources: Sources | None = None) -> list[str]:
    """Translation locales from `strings*.xml` in any module and nesting depth."""
    if sources is None:
        from ...sources import Sources as ProjectSources

        sources = ProjectSources(root)
    locales: set[str] = set()
    for rel in sources.paths(".xml"):
        if ANDROID_TEST_RES.search(rel):
            continue
        match = STRINGS_LOCALE_PATH.search(rel)
        if match and is_locale_qualifier(match.group("locale")):
            locales.add(match.group("locale"))
    return sorted(locales)


def load(root: Path) -> AndroidProject | None:
    settings = gradle.parse_settings(root)
    if settings is None:
        return None
    catalogs = gradle.load_catalog_set(settings.catalogs)
    conventions = gradle.ConventionIndex(root, settings.included_builds, catalogs)
    _, root_scripts = _root_build_parts(root, catalogs)
    included_dirs = tuple(bdir for bdir, _ in settings.included_builds)

    modules: dict[str, Module] = {}
    accessor_names: dict[str, str] = {}
    effective_texts: dict[str, str] = {}
    for path, folder in settings.modules:
        build = next(
            (folder / name for name in gradle.BUILD_FILES if (folder / name).is_file()),
            None,
        )
        resolved = conventions.resolve_module(folder, build)
        effective_texts[path] = resolved.effective_text
        module = Module(
            path,
            folder,
            build,
            _plugins(resolved.effective_text),
            flavors=_flavors(resolved.effective_text),
            applied_scripts=resolved.applied_scripts,
        )
        module.depends_on = set(PROJECT_DEP.findall(resolved.effective_text))
        for accessor in ACCESSOR_DEP.findall(resolved.effective_text):
            module.depends_on.add(_accessor_to_path(accessor))
        module.depends_on.discard(path)
        if match := NAMESPACE.search(resolved.own_text) or NAMESPACE.search(
            resolved.effective_text
        ):
            module.namespace = match.group(1)
        if match := APPLICATION_ID.search(resolved.own_text) or APPLICATION_ID.search(
            resolved.effective_text
        ):
            module.application_id = match.group(1)
        modules[path] = module
        accessor_names[_accessor_to_path(path.strip(":").replace(":", "."))] = path

    for module in modules.values():
        module.depends_on = {accessor_names.get(dep, dep) for dep in module.depends_on} & set(
            modules
        )
        module.depends_on.discard(module.path)

    _kmp_targets(root, modules, effective_texts, included_dirs, catalogs)
    uses: set[str] = set()
    for module in modules.values():
        uses |= module.plugins & {"compose", "hilt", "ksp", "kapt", "room", "koin", "kmp"}
    catalog_text = catalogs.raw_text().lower()
    uses |= {name for name in ("compose", "hilt", "room", "koin") if name in catalog_text}
    return AndroidProject(
        root,
        modules,
        settings.settings_file,
        uses,
        included_builds=included_dirs,
        settings_files=settings.settings_files,
        catalog_files=catalogs.files(),
        root_applied_scripts=root_scripts,
        _effective_texts=effective_texts,
    )


def _kmp_targets(
    root: Path,
    modules: dict[str, Module],
    texts: dict[str, str],
    included_builds: tuple[Path, ...],
    catalogs: gradle.CatalogSet,
) -> None:
    """Each Kotlin Multiplatform module's targets: from its build file and convention plugins,
    else from its source set folders."""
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
                shared = shared_build_text(root, included_builds, catalogs)
            library = library or kmp.is_android_library(shared)
            found = kmp.targets_from_folders(module.dir, library)
            known = {t.name for t in module.kmp_targets}
            module.kmp_targets += [t for t in found if t.name not in known]


def variant_task_name(variant: str) -> str:
    """'freeDebug' -> 'FreeDebug', 'debug' -> 'Debug'."""
    return variant[:1].upper() + variant[1:]
