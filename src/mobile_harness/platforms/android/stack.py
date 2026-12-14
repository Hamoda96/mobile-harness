"""What an Android project is built with: libraries, design system, code generation and
database. It reads build files and sources as text; nothing runs."""

from __future__ import annotations

import re
from pathlib import Path

from ...sources import Sources, plural, short_list
from . import gradle
from .project import AndroidProject

# (group, name, pattern). Patterns run on build files, convention plugins and version
# catalogs, where `group = "x", name = "y"` entries are first rewritten as `x:y`.
LIBRARIES: list[tuple[str, str, str]] = [
    ("DI", "Hilt", r"com\.google\.dagger:hilt-android|com\.google\.dagger\.hilt|dagger\.hilt\."),
    ("DI", "Koin", r"io\.insert-koin"),
    ("DI", "Dagger", r"com\.google\.dagger:dagger\b"),
    ("DI", "Metro", r"dev\.zacsweers\.metro"),
    ("DI", "kotlin-inject", r"me\.tatarka\.inject"),
    ("Network", "Retrofit", r"com\.squareup\.retrofit2"),
    ("Network", "OkHttp", r"com\.squareup\.okhttp3"),
    ("Network", "Ktor client", r"io\.ktor:ktor-client"),
    ("Network", "Apollo GraphQL", r"com\.apollographql\.apollo"),
    ("Network", "Volley", r"com\.android\.volley"),
    (
        "Serialization",
        "kotlinx.serialization",
        r"kotlinx-serialization|kotlin\.plugin\.serialization|plugin\.serialization",
    ),
    ("Serialization", "Moshi", r"com\.squareup\.moshi"),
    ("Serialization", "Gson", r"com\.google\.code\.gson"),
    ("Images", "Coil", r"io\.coil-kt"),
    ("Images", "Glide", r"com\.github\.bumptech\.glide"),
    ("Images", "Picasso", r"com\.squareup\.picasso"),
    ("Images", "Fresco", r"com\.facebook\.fresco"),
    ("Storage", "Room", r"androidx\.room"),
    ("Storage", "SQLDelight", r"app\.cash\.sqldelight|com\.squareup\.sqldelight"),
    ("Storage", "Realm", r"io\.realm"),
    ("Storage", "ObjectBox", r"io\.objectbox"),
    ("Storage", "DataStore", r"androidx\.datastore"),
    ("Navigation", "Navigation 3", r"androidx\.navigation3"),
    ("Navigation", "Navigation Compose", r"navigation-compose"),
    ("Navigation", "Navigation with Fragments", r"navigation-fragment"),
    ("Navigation", "Compose Destinations", r"raamcosta\.compose-destinations"),
    ("Navigation", "Voyager", r"cafe\.adriel\.voyager"),
    ("Navigation", "Decompose", r"com\.arkivanov\.decompose"),
    ("Async", "Coroutines", r"kotlinx-coroutines"),
    ("Async", "RxJava", r"io\.reactivex\.rxjava"),
    ("UI", "Jetpack Compose", r"androidx\.compose|compose-bom|kotlin\.plugin\.compose"),
    ("UI", "View binding", r"viewBinding\s*(?:=\s*)?true|viewBinding\s*\{\s*enabled"),
    ("UI", "Data binding", r"dataBinding\s*(?:=\s*)?true|dataBinding\s*\{\s*enabled"),
    ("Tests", "JUnit 4", r"\bjunit:junit\b"),
    ("Tests", "JUnit 5", r"org\.junit\.jupiter|junit-jupiter"),
    ("Tests", "MockK", r"io\.mockk"),
    ("Tests", "Mockito", r"org\.mockito"),
    ("Tests", "Turbine", r"app\.cash\.turbine"),
    ("Tests", "Robolectric", r"org\.robolectric"),
    ("Tests", "Kotest", r"io\.kotest"),
    ("Tests", "Compose UI tests", r"ui-test-junit4|androidx\.compose\.ui:ui-test"),
    ("Tests", "Espresso", r"androidx\.test\.espresso|espresso-core"),
    ("Screenshot tests", "Roborazzi", r"io\.github\.takahirom\.roborazzi"),
    ("Screenshot tests", "Paparazzi", r"app\.cash\.paparazzi"),
    (
        "Screenshot tests",
        "Compose Preview Screenshot Testing",
        r"com\.android\.compose\.screenshot",
    ),
    ("Code checks", "detekt", r"io\.gitlab\.arturbosch\.detekt|dev\.detekt"),
    ("Code checks", "ktlint", r"ktlint"),
    ("Code checks", "Spotless", r"com\.diffplug\.spotless"),
    ("Monitoring", "Crashlytics", r"firebase-crashlytics|firebase\.crashlytics"),
    ("Monitoring", "Sentry", r"io\.sentry"),
]
CATALOG_ENTRY = re.compile(r"group\s*=\s*\"([^\"]+)\"\s*,\s*name\s*=\s*\"([^\"]+)\"")
CODEGEN = {
    "Apollo GraphQL (from .graphql files)": r"com\.apollographql\.apollo",
    "SQLDelight (from .sq files)": r"app\.cash\.sqldelight|com\.squareup\.sqldelight",
    "Protocol Buffers": r"com\.google\.protobuf",
    "Wire (from .proto files)": r"com\.squareup\.wire",
    "OpenAPI Generator": r"org\.openapi\.generator",
}
DESIGN_MODULE = re.compile(r"design-?system|ui-?kit|ui-?components", re.I)
THEME_FUN = re.compile(r"@Composable\s+(?:\w+\s+)*fun\s+\w*Theme\s*\(")
ROOM_DB = re.compile(r"@Database\s*\(")
ROOM_CLASS = re.compile(r"abstract\s+class\s+(\w+)\s*:\s*RoomDatabase")
ROOM_VERSION = re.compile(r"\bversion\s*=\s*(\d+)")
ROOM_ENTITIES = re.compile(r"entities\s*=\s*(?:\[|arrayOf\(|\{)([^\]\)}]*)")
MIGRATION = re.compile(r"\bMigration\s*\(\s*\d+\s*,\s*\d+\s*\)")
AUTO_MIGRATION = re.compile(r"\bAutoMigration\s*\(")


def _build_logic_prefixes(root: Path, project: AndroidProject | None) -> tuple[str, ...]:
    prefixes = {"buildSrc/", "build-logic/"}
    resolved_root = root.resolve()
    if project is not None:
        for bdir in project.included_builds:
            try:
                rel = bdir.resolve().relative_to(resolved_root).as_posix()
            except ValueError:
                continue
            if rel and rel != ".":
                prefixes.add(rel.rstrip("/") + "/")
    return tuple(sorted(prefixes))


def _in_build_logic(rel: str, prefixes: tuple[str, ...]) -> bool:
    if rel.startswith(prefixes):
        return True
    parts = rel.split("/")[:-1]
    return any(p == "buildSrc" or p == "build-logic" or p.endswith("-build-logic") for p in parts)


def build_text(sources: Sources, project: AndroidProject | None = None) -> str:
    """Build files, convention plugins, script plugins and version catalogs."""
    files = sources.files(".gradle", ".gradle.kts", ".versions.toml")
    prefixes = _build_logic_prefixes(sources.root, project)
    plugins = [
        f
        for f in sources.files(".kt", ".kts", ".java", ".groovy")
        if _in_build_logic(f.rel, prefixes) and f not in files
    ]
    text = "\n".join(f.text for f in [*files, *plugins])
    return text + "\n" + "\n".join(f"{g}:{n}" for g, n in CATALOG_ENTRY.findall(text))


def libraries(text: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for group, name, pattern in LIBRARIES:
        if re.search(pattern, text):
            found.setdefault(group, []).append(name)
    if "Navigation 3" in found.get("Navigation", []):
        # Navigation 3 artifacts are also named navigation3-...-compose.
        found["Navigation"] = [n for n in found["Navigation"] if n != "Navigation Compose"] or [
            "Navigation 3"
        ]
    return found


def design_system(project: AndroidProject, sources: Sources) -> list[str]:
    lines = []
    modules = [m.path for m in project.modules.values() if DESIGN_MODULE.search(m.path)]
    if modules:
        lines.append(f"Design system module: {', '.join(sorted(modules))} [detected]")
    theme_dirs: dict[str, list[str]] = {}
    for f in sources.main(".kt"):
        if THEME_FUN.search(f.text) and "MaterialTheme" in f.text:
            folder = f.rel.rsplit("/", 1)[0]
            siblings = [
                g.name
                for g in sources.main(".kt")
                if g.rel.rsplit("/", 1)[0] == folder
                and re.match(
                    r"(?:Color|Colors|Type|Typography|Dimens|Spacing|Shape)s?\.kt$", g.name
                )
            ]
            theme_dirs[folder] = sorted({f.name, *siblings})
    for folder, files in list(theme_dirs.items())[:3]:
        lines.append(f"Compose theme: {folder} ({', '.join(files)}) [detected]")
    xml = {}
    for name in ("colors.xml", "dimens.xml", "themes.xml"):
        count = sum(1 for rel in sources.paths(name) if "/res/values/" in f"/{rel}")
        if count:
            xml[name] = count
    if xml:
        lines.append(
            "XML resources: "
            + ", ".join(f"{name} in {plural(n, 'module')}" for name, n in xml.items())
            + " [detected]"
        )
    if lines:
        lines.append("Use the theme and shared components above: no hardcoded colors or sizes.")
    return lines


def codegen(project: AndroidProject, sources: Sources) -> list[str]:
    lines = []
    for plugin, label in (("ksp", "KSP"), ("kapt", "kapt")):
        modules = sorted(m.path for m in project.modules.values() if plugin in m.plugins)
        if modules:
            lines.append(f"{label} in {short_list(modules)} [detected]")
    by_label: dict[str, list[str]] = {}
    for path in sorted(project.modules):
        active = gradle.strip_apply_false(project.effective_build_text(path))
        for label, pattern in CODEGEN.items():
            if re.search(pattern, active):
                by_label.setdefault(label, []).append(path)
    for label, modules in by_label.items():
        lines.append(f"{label} in {short_list(modules)} [detected]")
    for f in sources.files("build.gradle.kts", "build.gradle"):
        if project.module_for(f.rel) is not None:
            continue
        active = gradle.strip_apply_false(gradle.strip_comments(f.text))
        for label, pattern in CODEGEN.items():
            if label not in by_label and re.search(pattern, active):
                module = "/".join(f.rel.split("/")[:-1]) or "the root project"
                line = f"{label} in {module} [detected]"
                if line not in lines:
                    lines.append(line)
    if lines:
        lines.append(
            "Generated code lives under build/generated. Never edit it: the build makes it again."
        )
    return lines


def database(project: AndroidProject, sources: Sources) -> list[str]:
    lines = []
    migrations = auto = 0
    for f in sources.main(".kt", ".java"):
        migrations += len(MIGRATION.findall(f.text))
        auto += len(AUTO_MIGRATION.findall(f.text))
        if not ROOM_DB.search(f.text):
            continue
        name = ROOM_CLASS.search(f.text)
        version = ROOM_VERSION.search(f.text.split("@Database", 1)[1])
        entities = ROOM_ENTITIES.search(f.text)
        count = (
            entities.group(1).count("::class") + entities.group(1).count(".class")
            if entities
            else 0
        )
        lines.append(
            f"Room: {name.group(1) if name else f.name}"
            + (f", version {version.group(1)}" if version else "")
            + (f", {count} entities" if count else "")
            + f" ({f.rel}) [detected]"
        )
    if lines:
        schema_dirs = sorted(
            {
                rel.split("/schemas/", 1)[0] + "/schemas"
                for rel in sources.paths(".json")
                if "/schemas/" in f"/{rel}" and re.search(r"/\d+\.json$", rel)
            }
        )
        lines.append(
            f"Room schemas: {', '.join(schema_dirs)} [detected]"
            if schema_dirs
            else "Room schemas: no exported schema folder found [unsure]"
        )
        lines.append(
            f"Migrations: {plural(migrations, 'Migration object')}, {plural(auto, 'AutoMigration')}"
        )
    sq = sources.paths(".sq")
    if sq:
        sqm = sources.paths(".sqm")
        lines.append(
            f"SQLDelight: {plural(len(sq), '.sq file')}, {plural(len(sqm), '.sqm migration')} "
            "[detected]"
        )
    if lines:
        lines.append(
            "A schema change needs a version bump and a migration, with a test, so users keep "
            "their data."
        )
    return lines


def describe(root: Path, project: AndroidProject, sources: Sources | None = None) -> list[str]:
    """Markdown lines for the understanding file."""
    sources = sources or Sources(root)
    text = build_text(sources, project)
    lines = ["", "## Stack [detected]"]
    found = libraries(text)
    lines += [f"- {group}: {', '.join(names)}" for group, names in found.items()] or [
        "- Nothing detected in the build files."
    ]
    for title, part in (
        ("Design system", design_system(project, sources)),
        ("Code generation", codegen(project, sources)),
        ("Database", database(project, sources)),
    ):
        if part:
            lines += ["", f"## {title}", *[f"- {line}" for line in part]]
    return lines
