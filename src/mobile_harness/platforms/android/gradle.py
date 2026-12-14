"""Static text readers for Gradle settings, version catalogs, script plugins and
convention plugins. Never runs Gradle; stdlib only."""

from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..detect import SKIP_DIRS

QUOTED = re.compile(r"[\"']([^\"']+)[\"']")
ROOT_NAME = re.compile(r"\brootProject\.name\s*=\s*[\"']([^\"']+)[\"']")
PROJECT_DIR = re.compile(
    r"(?:findProject|project)\(\s*[\"'](:[^\"']+)[\"']\s*\)\??\.projectDir\s*=\s*"
    r"(?:(?:new\s+)?File\s*\(\s*(?:[^,)\"']+,\s*)?|file\s*\(\s*)?"
    r"[\"']([^\"']+)[\"']"
)
APPLY_FROM_PATTERNS = (
    re.compile(r"\bapply\s*\(\s*from\s*=\s*(?:(?:rootProject\.)?file\s*\(\s*)?[\"']([^\"']+)[\"']"),
    re.compile(r"\bapply\s*\(\s*mapOf\s*\(\s*[\"']from[\"']\s+to\s+[\"']([^\"']+)[\"']"),
    re.compile(
        r"\bapply\s*\(?\s*from\s*:\s*(?:(?:rootProject\.)?file\s*\(\s*)?[\"']([^\"']+)[\"']"
    ),
)
INCLUDE_CALL = re.compile(r"(?<![.\w:])\binclude\b")
INCLUDE_BUILD_CALL = re.compile(r"(?<![.\w:])\bincludeBuild\b")
CLASS_DEF = re.compile(r"(?:^|\s)(?:data\s+)?class\s+(\w+)\s*\(")
FUNC_DEF = re.compile(r"(?:^|\n)[ \t]*(?:(?:private|internal|public)\s+)*(?:fun|def)\s+(\w+)\s*\(")
COLLECTION_START = re.compile(
    r"\b(?P<kind>listOf|mutableListOf|setOf|arrayOf|sequenceOf|mapOf)\s*\("
)
FOR_COLLECTION = re.compile(
    r"\bfor\s*\([^)]*\bin\s+(?P<kind>listOf|mutableListOf|setOf|arrayOf|sequenceOf|mapOf)\s*\("
)
LIST_FILES_DIR = re.compile(
    r"(?:file\s*\(\s*|File\s*\(\s*(?:rootDir|settingsDir)\s*,\s*)[\"']([^\"']+)[\"']\s*\)"
    r"\s*\??\.\s*listFiles\s*\("
)
REPLACE_DEFAULT = re.compile(r"\.replace\(\s*[\"']([^\"']+)[\"']\s*,\s*[\"']([^\"']*)[\"']\s*\)")
PAIR_TO = re.compile(r"[\"']([^\"']+)[\"']\s+to\s+[\"']([^\"']+)[\"']")
GROOVY_MAP_PAIR = re.compile(r"[\"']([^\"']+)[\"']\s*:\s*[\"']([^\"']+)[\"']")
PLUGIN_ID_CALL = re.compile(r"(?<![.\w])\bid\s*(?:\(\s*|\s+)[\"']([^\"']+)[\"']")
PLUGIN_ALIAS_CALL = re.compile(r"\balias\s*\(\s*(?:rootProject\.)?(\w+)\.plugins\.([\w.]+)\s*\)")
PLUGIN_ID_FROM_CATALOG = re.compile(
    r"(?:\bid\s*\(|plugin\s*[:=])\s*(?:rootProject\.)?(\w+)\.plugins\.([\w.]+)\.get\(\)\.pluginId"
)
APPLY_PLUGIN_CALL = re.compile(r"\bapply\s*(?:\(\s*plugin\s*=|\s+plugin\s*:)\s*[\"']([^\"']+)[\"']")
MANAGER_APPLY_STR = re.compile(
    r"\b(?:pluginManager|plugins)\.apply\s*\(\s*[\"']([^\"']+)[\"']\s*\)"
)
MANAGER_APPLY_BLOCK = re.compile(r"\b(?:pluginManager|plugins)\.apply\s*\{")
CATALOG_PLUGIN_CALL = re.compile(
    r"\b(\w+)\.(?:plugin|findPlugin)\s*\(\s*(?:name\s*=\s*)?[\"']([^\"']+)[\"']\s*\)"
)
KOTLIN_SHORTHAND = re.compile(r"(?<![.\w])\bkotlin\s*\(\s*[\"']([^\"']+)[\"']\s*\)")
PACKAGE_DECL = re.compile(r"^\s*package\s+([\w.]+)", re.M)
CLASS_DECL = re.compile(r"\bclass\s+(\w+)\b")
HELPER_FUN = re.compile(
    r"(?:^|\n)[ \t]*(?:(?:public|internal|private|inline)\s+)*fun\s+"
    r"(?:<[^>]+>\s*)?(?:[\w.<>, ?*]+\.)?(\w+)\s*\("
)
GRADLE_PLUGIN_BLOCK = re.compile(r"\bgradlePlugin\s*\{")
IMPL_CLASS = re.compile(r"\bimplementationClass\s*=?\s*[\"']([^\"']+)[\"']")
REG_ID_STR = re.compile(r"(?<![.\w])\bid\s*(?:=\s*|\s+)[\"']([^\"']+)[\"']")
REG_ID_CATALOG = re.compile(r"(?<![.\w])\bid\s*=\s*(\w+)\.plugins\.([\w.]+)\.get\(\)\.pluginId")
CATALOG_CREATE = re.compile(r"\bcreate\s*\(\s*[\"'](\w+)[\"']\s*\)\s*\{")
CATALOG_FROM_FILES = re.compile(r"\bfrom\s*\(\s*files\s*\(\s*[\"']([^\"']+)[\"']\s*\)\s*\)")
BUILD_FILES = ("build.gradle.kts", "build.gradle")
SETTINGS_FILES = ("settings.gradle.kts", "settings.gradle")
SKIP_HELPER_CALLS = frozenset(
    {
        "apply",
        "configure",
        "dependencies",
        "add",
        "project",
        "file",
        "files",
        "listOf",
        "mapOf",
        "setOf",
        "with",
        "run",
        "let",
        "also",
        "getByType",
        "getByName",
        "named",
        "findLibrary",
        "findPlugin",
        "findVersion",
        "library",
        "plugin",
        "version",
        "namespace",
        "create",
        "register",
        "filter",
        "forEach",
        "map",
        "println",
        "error",
        "check",
        "require",
        "lazy",
        "try",
        "if",
        "when",
        "while",
        "for",
        "catch",
    }
)


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"(^|\s)//[^\n]*", r"\1", text)


def strip_apply_false(text: str) -> str:
    return "\n".join(
        line for line in text.splitlines() if not re.search(r"\bapply\s*\(?\s*false\b", line)
    )


def find_balanced(text: str, open_idx: int, open_ch: str = "(", close_ch: str = ")") -> int:
    """Index of the matching close delimiter for `text[open_idx]`, or `len(text)`."""
    depth = 0
    i = open_idx
    n = len(text)
    while i < n:
        ch = text[i]
        if text[i : i + 3] == '"""':
            end = text.find('"""', i + 3)
            i = n if end == -1 else end + 3
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            while i < n and text[i] != quote:
                if text[i] == "\\":
                    i += 1
                i += 1
            i += 1
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n


def norm_alias(name: str) -> str:
    """Normalize Gradle catalog keys: 'android-library', 'androidLibrary', 'android.library'."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1.\2", name)
    return re.sub(r"[-_.]+", ".", spaced).strip(".").lower()


def _has_build_file(folder: Path) -> bool:
    return any((folder / name).is_file() for name in BUILD_FILES)


def _has_settings_file(folder: Path) -> bool:
    return any((folder / name).is_file() for name in SETTINGS_FILES)


# ---- version catalogs -----------------------------------------------------------------------


@dataclass
class Catalog:
    name: str
    path: Path
    plugins: dict[str, str] = field(default_factory=dict)  # norm alias -> plugin id
    libraries: dict[str, str] = field(default_factory=dict)  # norm alias -> group:name
    versions: dict[str, str] = field(default_factory=dict)  # norm alias -> version
    plugin_versions: dict[str, str] = field(default_factory=dict)  # plugin id -> version
    library_versions: dict[str, str] = field(default_factory=dict)  # group:name -> version
    raw_text: str = ""


@dataclass
class CatalogSet:
    by_name: dict[str, Catalog] = field(default_factory=dict)

    def resolve_plugin(self, alias: str, catalog_name: str | None = None) -> str | None:
        key = norm_alias(alias)
        if catalog_name and catalog_name in self.by_name:
            found = self.by_name[catalog_name].plugins.get(key)
            if found:
                return found
        for cat in self.by_name.values():
            found = cat.plugins.get(key)
            if found:
                return found
        return None

    def resolve_library(self, alias: str, catalog_name: str | None = None) -> str | None:
        key = norm_alias(alias)
        if catalog_name and catalog_name in self.by_name:
            found = self.by_name[catalog_name].libraries.get(key)
            if found:
                return found
        for cat in self.by_name.values():
            found = cat.libraries.get(key)
            if found:
                return found
        return None

    def files(self) -> tuple[Path, ...]:
        seen: set[Path] = set()
        result: list[Path] = []
        for cat in self.by_name.values():
            resolved = cat.path.resolve()
            if resolved not in seen:
                seen.add(resolved)
                result.append(cat.path)
        return tuple(result)

    def raw_text(self) -> str:
        return "\n".join(cat.raw_text for cat in self.by_name.values())

    def merged_with(self, override: CatalogSet) -> CatalogSet:
        combined = dict(override.by_name)
        for name, cat in self.by_name.items():
            combined.setdefault(name, cat)
        return CatalogSet(combined)


def _extract_version(spec: object, versions: dict[str, str]) -> str:
    if isinstance(spec, str):
        return spec
    if isinstance(spec, dict):
        if isinstance(spec.get("ref"), str):
            return versions.get(norm_alias(spec["ref"]), "")
        for key in ("strictly", "require", "prefer"):
            if isinstance(spec.get(key), str):
                return spec[key]
    return ""


def load_catalog(name: str, path: Path) -> Catalog:
    raw = read_text(path)
    cat = Catalog(name=name, path=path, raw_text=raw)
    if not raw.strip():
        return cat
    try:
        data = tomllib.loads(raw)
    except ValueError:
        return cat
    if not isinstance(data, dict):
        return cat
    raw_versions = data.get("versions")
    if isinstance(raw_versions, dict):
        for key, val in raw_versions.items():
            ver = _extract_version(val, {})
            if ver:
                cat.versions[norm_alias(key)] = ver
    raw_plugins = data.get("plugins")
    if isinstance(raw_plugins, dict):
        for key, val in raw_plugins.items():
            pid = ""
            ver = ""
            if isinstance(val, str):
                parts = val.split(":", 1)
                pid = parts[0].strip()
                ver = parts[1].strip() if len(parts) > 1 else ""
            elif isinstance(val, dict) and isinstance(val.get("id"), str):
                pid = val["id"].strip()
                ver = _extract_version(val.get("version"), cat.versions)
            if pid:
                cat.plugins[norm_alias(key)] = pid
                if ver:
                    cat.plugin_versions[pid] = ver
    raw_libs = data.get("libraries")
    if isinstance(raw_libs, dict):
        for key, val in raw_libs.items():
            coord = ""
            ver = ""
            if isinstance(val, str):
                parts = val.split(":")
                if len(parts) >= 2:
                    coord = f"{parts[0]}:{parts[1]}"
                    ver = parts[2] if len(parts) >= 3 else ""
            elif isinstance(val, dict):
                if isinstance(val.get("module"), str):
                    coord = val["module"].strip()
                elif isinstance(val.get("group"), str) and isinstance(val.get("name"), str):
                    coord = f"{val['group'].strip()}:{val['name'].strip()}"
                ver = _extract_version(val.get("version"), cat.versions)
            if coord:
                cat.libraries[norm_alias(key)] = coord
                if ver:
                    cat.library_versions[coord] = ver
    return cat


def extract_catalog_declarations(text: str, base_dir: Path, root: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for match in CATALOG_CREATE.finditer(text):
        name = match.group(1)
        end = find_balanced(text, match.end() - 1, "{", "}")
        body = text[match.end() : end]
        if from_match := CATALOG_FROM_FILES.search(body):
            rel = from_match.group(1)
            candidate = resolve_script_path(rel, base_dir=base_dir, root=root)
            if candidate is not None:
                found[name] = candidate
    return found


def load_catalog_set(declarations: dict[str, Path]) -> CatalogSet:
    return CatalogSet(
        {name: load_catalog(name, path) for name, path in declarations.items() if path.is_file()}
    )


# ---- apply(from = ...) and includeBuild -----------------------------------------------------


def extract_apply_from(text: str) -> list[str]:
    found: list[str] = []
    for pattern in APPLY_FROM_PATTERNS:
        for match in pattern.finditer(text):
            raw = match.group(1).strip()
            if raw and not raw.startswith(("http://", "https://")) and raw not in found:
                found.append(raw)
    return found


def _substitute_gradle_vars(raw: str, *, base_dir: Path, root: Path) -> str | None:
    text = raw
    root_tokens = (
        "${rootDir}",
        "$rootDir",
        "${rootProject.projectDir}",
        "${settingsDir}",
        "$settingsDir",
    )
    for token in root_tokens:
        text = text.replace(token, str(root))
    for token in ("${projectDir}", "$projectDir"):
        text = text.replace(token, str(base_dir))
    if "$" in text:
        return None
    return text


def resolve_script_path(raw: str, *, base_dir: Path, root: Path) -> Path | None:
    expanded = _substitute_gradle_vars(raw, base_dir=base_dir, root=root)
    if expanded is None:
        return None
    candidate = Path(expanded)
    if candidate.is_absolute():
        return candidate if candidate.is_file() else None
    for anchor in (base_dir, root):
        resolved = (anchor / candidate).resolve()
        if resolved.is_file():
            return resolved
    return None


def _include_build_candidates(expr: str, root_name: str | None) -> list[str]:
    if_match = re.search(r"\bif\s*\(", expr)
    if if_match:
        cond_open = if_match.end() - 1
        cond_close = find_balanced(expr, cond_open, "(", ")")
        cond = expr[cond_open + 1 : cond_close]
        rest = expr[cond_close + 1 :]
        # Evaluate `rootProject.name == "foo"` / `!= "foo"` when known.
        name_cmp = re.search(r"\brootProject\.name\s*(==|!=)\s*[\"']([^\"']+)[\"']", cond)
        if name_cmp and root_name is not None:
            op, expected = name_cmp.group(1), name_cmp.group(2)
            truth = (root_name == expected) if op == "==" else (root_name != expected)
            then_part, else_part = _split_if_else(rest)
            chosen = then_part if truth else else_part
            if chosen:
                return QUOTED.findall(chosen)
        # Otherwise ignore condition text so comparison strings are never treated as paths.
        expr = expr[: if_match.start()] + " " + rest
    cleaned = re.sub(r"(?:==|!=)\s*[\"'][^\"']*[\"']", "", expr)
    return QUOTED.findall(cleaned)


def _split_if_else(rest: str) -> tuple[str, str]:
    stripped = rest.lstrip()
    if stripped.startswith("{"):
        end = find_balanced(stripped, 0, "{", "}")
        then_part = stripped[1:end]
        after = stripped[end + 1 :].lstrip()
        if after.startswith("else"):
            return then_part, after[4:]
        return then_part, ""
    parts = re.split(r"\belse\b", stripped, maxsplit=1)
    return (parts[0], parts[1]) if len(parts) == 2 else (parts[0], "")


def extract_include_builds(
    text: str, *, base_dir: Path, root: Path, root_name: str | None
) -> list[Path]:
    raw_paths: list[str] = []
    for match in INCLUDE_BUILD_CALL.finditer(text):
        after = match.end()
        while after < len(text) and text[after] in " \t":
            after += 1
        if after < len(text) and text[after] == "(":
            close = find_balanced(text, after, "(", ")")
            expr = text[after + 1 : close]
            raw_paths += _include_build_candidates(expr, root_name)
        else:
            line_end = text.find("\n", after)
            rest = text[after : len(text) if line_end == -1 else line_end]
            if quoted := re.match(r"[\"']([^\"']+)[\"']", rest):
                raw_paths.append(quoted.group(1))
    resolved_root = root.resolve()
    found: list[Path] = []
    seen: set[Path] = set()
    for raw in raw_paths:
        expanded = _substitute_gradle_vars(raw, base_dir=base_dir, root=root)
        if expanded is None:
            continue
        cand = Path(expanded)
        for anchor in (root, base_dir):
            path = cand.resolve() if cand.is_absolute() else (anchor / cand).resolve()
            if path.is_dir() and path != resolved_root and path not in seen:
                seen.add(path)
                found.append(path)
                break
    return found


# ---- settings.gradle(.kts) module discovery -------------------------------------------------


@dataclass
class SettingsInfo:
    settings_file: Path
    settings_files: tuple[Path, ...]
    modules: list[tuple[str, Path]]  # (gradle path, resolved module dir)
    included_builds: tuple[tuple[Path, Path], ...]  # (build_dir, scope_dir)
    catalogs: dict[str, Path]
    root_name: str | None


def _normalize_gradle_path(name: str) -> str:
    clean = name.strip()
    return clean if clean.startswith(":") else f":{clean}"


def _parse_default_transform(params_text: str) -> tuple[list[str], Callable[[str], str] | None]:
    """Parse `(val name: String, val path: String = name.replace("-", "/"))`."""
    params = _split_top_level(params_text)
    names: list[str] = []
    transform: Callable[[str], str] | None = None
    for idx, param in enumerate(params):
        name_match = re.match(r"\s*(?:(?:val|var)\s+)?(\w+)", param)
        if name_match:
            names.append(name_match.group(1))
        if idx == 1 and "=" in param:
            default_expr = param.split("=", 1)[1].strip()
            transform = _compile_path_transform(default_expr)
    return names, transform


def _compile_path_transform(expr: str) -> Callable[[str], str] | None:
    if rep := REPLACE_DEFAULT.search(expr):
        old, new = rep.group(1), rep.group(2)
        return lambda value, a=old, b=new: value.replace(a, b)
    if tpl := re.match(r"^[\"']([^\"'$]*)\$\{?\w+(?:\.\w+)?\}?([^\"'$]*)[\"']$", expr):
        prefix, suffix = tpl.group(1), tpl.group(2)
        return lambda value, p=prefix, s=suffix: f"{p}{value}{s}"
    return None


def _split_top_level(text: str) -> list[str]:
    parts: list[str] = []
    start = 0
    depth = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in ("'", '"'):
            quote = ch
            i += 1
            while i < n and text[i] != quote:
                if text[i] == "\\":
                    i += 1
                i += 1
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
        i += 1
    if tail := text[start:].strip():
        parts.append(tail)
    return parts


def _extract_call_args(args_text: str, param_names: list[str]) -> tuple[str | None, str | None]:
    """Extract first and optional second string argument (positional or named)."""
    parts = _split_top_level(args_text)
    positional: list[str] = []
    named: dict[str, str] = {}
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if eq := re.match(r"^(\w+)\s*=\s*[\"']([^\"']+)[\"']$", part):
            named[eq.group(1)] = eq.group(2)
        elif quoted := re.match(r"^[\"']([^\"']+)[\"']$", part):
            positional.append(quoted.group(1))
    first = positional[0] if positional else (named.get(param_names[0]) if param_names else None)
    second = (
        positional[1]
        if len(positional) >= 2
        else (named.get(param_names[1]) if len(param_names) >= 2 else None)
    )
    if first is None and named:
        vals = list(named.values())
        first = vals[0]
        second = vals[1] if len(vals) >= 2 else None
    return first, second


def _extract_include_affix(body: str) -> tuple[str, str]:
    """From `include(":feature:${it}")` return (`":feature:"`, `""`)."""
    match = re.search(
        r"(?<![.\w:])\binclude\s*(?:\(\s*|\s+)[\"']([^\"'$]*)\$\{?[^}\"']+\}?([^\"'$]*)[\"']",
        body,
    )
    if match:
        return match.group(1), match.group(2)
    return "", ""


def _extract_dir_transform(body: str) -> Callable[[str], str] | None:
    match = re.search(
        r"\.projectDir\s*=\s*(?:(?:new\s+)?File\s*\(\s*(?:[^,)\"']+,\s*)?|file\s*\(\s*)?"
        r"[\"']([^\"'$]*)\$\{?[^}\"']+\}?([^\"'$]*)[\"']",
        body,
    )
    if match:
        prefix, suffix = match.group(1), match.group(2)
        return lambda value, p=prefix, s=suffix: f"{p}{value}{s}"
    return None


def _parse_static_includes(text: str) -> tuple[list[str], bool]:
    paths: list[str] = []
    saw_dynamic = False
    for match in INCLUDE_CALL.finditer(text):
        after = match.end()
        while after < len(text) and text[after] in " \t":
            after += 1
        if after < len(text) and text[after] == "(":
            close = find_balanced(text, after, "(", ")")
            inside = text[after + 1 : close]
            quoted = QUOTED.findall(inside)
            if not quoted and inside.strip():
                saw_dynamic = True
            for raw in quoted:
                if "$" in raw:
                    saw_dynamic = True
                else:
                    path = _normalize_gradle_path(raw)
                    if path not in paths:
                        paths.append(path)
        else:
            # Groovy non-parenthesized `include ':a', ':b'` (with optional trailing comma lines).
            pos = after
            chunk_lines: list[str] = []
            while pos < len(text):
                line_end = text.find("\n", pos)
                line = text[pos : len(text) if line_end == -1 else line_end]
                if not chunk_lines and not re.match(r"[\"']", line):
                    break
                chunk_lines.append(line)
                if not line.rstrip().endswith(",") or line_end == -1:
                    break
                pos = line_end + 1
            if chunk_lines:
                chunk = "\n".join(chunk_lines)
                for raw in QUOTED.findall(chunk):
                    if "$" in raw:
                        saw_dynamic = True
                    else:
                        path = _normalize_gradle_path(raw)
                        if path not in paths:
                            paths.append(path)
    return paths, saw_dynamic


def _parse_dynamic_settings(
    text: str, *, base_dir: Path, root: Path, excluded_dirs: set[Path]
) -> list[tuple[str, str | None]]:
    """Extract (gradle_path, raw_dir_or_none) from dynamic Kotlin/Groovy settings idioms."""
    found: list[tuple[str, str | None]] = []
    classes: dict[str, tuple[list[str], Callable[[str], str] | None]] = {}
    for match in CLASS_DEF.finditer(text):
        cls_name = match.group(1)
        close = find_balanced(text, match.end() - 1, "(", ")")
        classes[cls_name] = _parse_default_transform(text[match.end() : close])

    # 1. Helper functions that call `include(...)`.
    for match in FUNC_DEF.finditer(text):
        fn_name = match.group(1)
        params_close = find_balanced(text, match.end() - 1, "(", ")")
        brace = text.find("{", params_close)
        if brace == -1:
            continue
        body_close = find_balanced(text, brace, "{", "}")
        body = text[brace + 1 : body_close]
        if not INCLUDE_CALL.search(body):
            continue
        param_names, default_dir = _parse_default_transform(text[match.end() : params_close])
        prefix, suffix = _extract_include_affix(body)
        dir_fn = default_dir or _extract_dir_transform(body)
        call_re = re.compile(rf"(?<![.\w])\b{re.escape(fn_name)}\s*\(")
        for call in call_re.finditer(text):
            if match.start() <= call.start() <= body_close:
                continue
            call_close = find_balanced(text, call.end() - 1, "(", ")")
            first, second = _extract_call_args(text[call.end() : call_close], param_names)
            if first and "$" not in first:
                path = _normalize_gradle_path(f"{prefix}{first}{suffix}")
                raw_dir = second or (dir_fn(first) if dir_fn else None)
                found.append((path, raw_dir))

    # 2. Collection loops: `listOf(...).forEach { include(...) }`, `mapOf(...).forEach { ... }`,
    #    `for (x in listOf(...)) { include(...) }`.
    for pattern in (COLLECTION_START, FOR_COLLECTION):
        for match in pattern.finditer(text):
            kind = match.group("kind")
            items_open = match.end() - 1
            items_close = find_balanced(text, items_open, "(", ")")
            items_text = text[items_open + 1 : items_close]
            after = text[items_close + 1 :]
            body = ""
            if pattern is FOR_COLLECTION:
                brace_rel = after.find("{")
                if brace_rel == -1:
                    continue
                brace_abs = items_close + 1 + brace_rel
                body_end = find_balanced(text, brace_abs, "{", "}")
                body = text[brace_abs + 1 : body_end]
            else:
                if re.match(r"\s*\.\s*forEach\s*\(\s*::include\s*\)", after):
                    body = "include(it)"
                else:
                    loop_match = re.match(
                        r"(?:\s*\.\s*(?:filter|map|distinct|sorted)\s*"
                        r"(?:\([^)]*\)|\{[^}]*\}))*\s*\.\s*(?:forEach|onEach|each)\s*\{",
                        after,
                    )
                    if not loop_match:
                        continue
                    brace_abs = items_close + 1 + loop_match.end() - 1
                    body_end = find_balanced(text, brace_abs, "{", "}")
                    body = text[brace_abs + 1 : body_end]
            if not INCLUDE_CALL.search(body):
                continue
            found += _extract_collection_entries(kind, items_text, body, classes)

    # 2b. Collections bound to a variable: `val mods = listOf(...); mods.forEach { include(...) }`.
    bound_collections: dict[str, tuple[str, str]] = {}
    for match in re.finditer(
        r"\b(?:val|var|def)\s+(\w+)\s*=\s*"
        r"(listOf|mutableListOf|setOf|arrayOf|sequenceOf|mapOf)\s*\(",
        text,
    ):
        close = find_balanced(text, match.end() - 1, "(", ")")
        bound_collections[match.group(1)] = (match.group(2), text[match.end() : close])
    if bound_collections:
        for_each_re = r"\b(\w+)\s*\.\s*(?:forEach|onEach|each)\s*(\{|\(\s*::include\s*\))"
        for match in re.finditer(for_each_re, text):
            var_name = match.group(1)
            if var_name not in bound_collections:
                continue
            kind, items_text = bound_collections[var_name]
            if match.group(2) == "{":
                body_end = find_balanced(text, match.end() - 1, "{", "}")
                body = text[match.end() : body_end]
            else:
                body = "include(it)"
            if INCLUDE_CALL.search(body):
                found += _extract_collection_entries(kind, items_text, body, classes)
        for match in re.finditer(r"\bfor\s*\([^)]*\bin\s+(\w+)\s*\)\s*\{", text):
            var_name = match.group(1)
            if var_name not in bound_collections:
                continue
            kind, items_text = bound_collections[var_name]
            body_end = find_balanced(text, match.end() - 1, "{", "}")
            body = text[match.end() : body_end]
            if INCLUDE_CALL.search(body):
                found += _extract_collection_entries(kind, items_text, body, classes)

    # 3. Groovy `[...].each { include ... }` lists/maps.
    for match in re.finditer(r"\[", text):
        end = find_balanced(text, match.start(), "[", "]")
        after = text[end + 1 :]
        each_match = re.match(r"\s*\.\s*each\s*\{", after)
        if not each_match:
            continue
        brace_abs = end + 1 + each_match.end() - 1
        body_end = find_balanced(text, brace_abs, "{", "}")
        body = text[brace_abs + 1 : body_end]
        if not INCLUDE_CALL.search(body):
            continue
        items_text = text[match.start() + 1 : end]
        prefix, suffix = _extract_include_affix(body)
        dir_fn = _extract_dir_transform(body)
        pairs = GROOVY_MAP_PAIR.findall(items_text)
        if pairs:
            for key, val in pairs:
                if "$" not in key and "$" not in val:
                    found.append((_normalize_gradle_path(f"{prefix}{key}{suffix}"), val))
        else:
            for item in QUOTED.findall(items_text):
                if "$" not in item:
                    found.append(
                        (
                            _normalize_gradle_path(f"{prefix}{item}{suffix}"),
                            dir_fn(item) if dir_fn else None,
                        )
                    )

    # 4. Targeted directory listing: `file("feature").listFiles()...forEach { include(...) }`.
    for match in LIST_FILES_DIR.finditer(text):
        folder_rel = match.group(1)
        snippet = text[match.end() : match.end() + 400]
        if not INCLUDE_CALL.search(snippet):
            continue
        prefix, suffix = _extract_include_affix(snippet)
        folder = base_dir / folder_rel
        if not folder.is_dir():
            folder = root / folder_rel
        if folder.is_dir():
            for child in sorted(folder.iterdir()):
                if (
                    child.is_dir()
                    and child.name not in SKIP_DIRS
                    and not child.name.startswith(".")
                    and child.resolve() not in excluded_dirs
                    and _has_build_file(child)
                ):
                    if prefix or suffix:
                        gradle_path = _normalize_gradle_path(f"{prefix}{child.name}{suffix}")
                    else:
                        rel_path = f"{folder_rel.strip('/')}/{child.name}"
                        gradle_path = ":" + rel_path.replace("/", ":")
                    found.append((gradle_path, f"{folder_rel.strip('/')}/{child.name}"))
    return found


def _extract_collection_entries(
    kind: str,
    items_text: str,
    body: str,
    classes: dict[str, tuple[list[str], Callable[[str], str] | None]],
) -> list[tuple[str, str | None]]:
    found: list[tuple[str, str | None]] = []
    prefix, suffix = _extract_include_affix(body)
    dir_fn = _extract_dir_transform(body)
    if kind == "mapOf" or PAIR_TO.search(items_text):
        for key, val in PAIR_TO.findall(items_text):
            if "$" not in key and "$" not in val:
                found.append((_normalize_gradle_path(f"{prefix}{key}{suffix}"), val))
        if found:
            return found

    # Constructor calls like `ProjectDeclaration("android-app", "android/app")` or `Pair("a", "b")`.
    ctor_re = re.compile(r"\b([A-Z]\w*)\s*\(")
    ctors = list(ctor_re.finditer(items_text))
    if ctors:
        pos = 0
        for ctor in ctors:
            if ctor.start() < pos:
                continue
            cls_name = ctor.group(1)
            close = find_balanced(items_text, ctor.end() - 1, "(", ")")
            pos = close + 1
            param_names, default_dir = classes.get(cls_name, ([], None))
            first, second = _extract_call_args(items_text[ctor.end() : close], param_names)
            if first and "$" not in first:
                path = _normalize_gradle_path(f"{prefix}{first}{suffix}")
                raw_dir = second or (default_dir(first) if default_dir else None)
                if raw_dir is None and dir_fn is not None:
                    raw_dir = dir_fn(first)
                found.append((path, raw_dir))
        if found:
            return found

    for item in QUOTED.findall(items_text):
        if "$" not in item:
            found.append(
                (
                    _normalize_gradle_path(f"{prefix}{item}{suffix}"),
                    dir_fn(item) if dir_fn else None,
                )
            )
    return found


def _walk_fallback_modules(base_dir: Path, excluded_dirs: set[Path]) -> list[tuple[str, Path]]:
    """Fallback when a settings file uses dynamic `include` we could not statically resolve."""
    found: list[tuple[str, Path]] = []
    resolved_base = base_dir.resolve()
    for folder, dirs, files in os.walk(resolved_base):
        current = Path(folder)
        if current != resolved_base:
            if current in excluded_dirs or _has_settings_file(current):
                dirs[:] = []
                continue
            if any(name in files for name in BUILD_FILES):
                rel = current.relative_to(resolved_base).as_posix()
                found.append((":" + rel.replace("/", ":"), current))
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in SKIP_DIRS
            and d != "buildSrc"
            and not d.startswith(".")
            and (current / d).resolve() not in excluded_dirs
        )
    return found


def _resolve_module_dir(root: Path, script_dir: Path, path: str, raw_dir: str | None) -> Path:
    rel_dir = raw_dir if raw_dir is not None else path.strip(":").replace(":", "/")
    cand = Path(rel_dir)
    if cand.is_absolute():
        return cand
    if script_dir.resolve() == root.resolve():
        return root / cand
    at_script = script_dir / cand
    at_root = root / cand
    if _has_build_file(at_script):
        return at_script
    if _has_build_file(at_root):
        return at_root
    if at_script.is_dir():
        return at_script
    return at_root


def parse_settings(root: Path) -> SettingsInfo | None:
    root_settings = next((root / n for n in SETTINGS_FILES if (root / n).is_file()), None)
    if root_settings is None:
        return None
    root_text = strip_comments(read_text(root_settings))
    root_name_match = ROOT_NAME.search(root_text)
    root_name = root_name_match.group(1) if root_name_match else root.name

    settings_files: list[Path] = []
    included_builds: list[tuple[Path, Path]] = []
    seen_included: set[Path] = set()
    catalogs: dict[str, Path] = {}
    modules: dict[str, Path] = {}
    visited: set[Path] = set()

    resolved_root = root.resolve()

    def reanchor(path: Path) -> Path:
        resolved = path.resolve()
        try:
            return root / resolved.relative_to(resolved_root)
        except ValueError:
            return resolved

    def add_included(build_dir: Path, scope_dir: Path) -> None:
        resolved = build_dir.resolve()
        if resolved not in seen_included:
            seen_included.add(resolved)
            included_builds.append((reanchor(resolved), scope_dir.resolve()))

    def add_module(path: str, folder: Path) -> None:
        if path not in modules or (not _has_build_file(modules[path]) and _has_build_file(folder)):
            modules[path] = folder

    def visit(script_path: Path) -> None:
        resolved = script_path.resolve()
        if resolved in visited or not resolved.is_file():
            return
        visited.add(resolved)
        settings_files.append(script_path)
        text = strip_comments(read_text(script_path))
        script_dir = script_path.parent

        for bdir in extract_include_builds(
            text, base_dir=script_dir, root=root, root_name=root_name
        ):
            add_included(bdir, script_dir)
        for cat_name, cat_path in extract_catalog_declarations(text, script_dir, root).items():
            catalogs.setdefault(cat_name, cat_path)

        for applied_raw in extract_apply_from(text):
            applied = resolve_script_path(applied_raw, base_dir=script_dir, root=root)
            if applied is not None:
                visit(applied)

        custom_dirs = {
            path: raw_dir
            for path, raw_dir in PROJECT_DIR.findall(text)
            if "$" not in path and "$" not in raw_dir
        }
        static_paths, saw_dynamic = _parse_static_includes(text)
        before_count = len(modules)
        for path in static_paths:
            add_module(path, _resolve_module_dir(root, script_dir, path, custom_dirs.get(path)))

        excluded = {bdir.resolve() for bdir, _ in included_builds}
        dynamic_entries = _parse_dynamic_settings(
            text, base_dir=script_dir, root=root, excluded_dirs=excluded
        )
        for path, raw_dir in dynamic_entries:
            chosen_dir = raw_dir or custom_dirs.get(path)
            add_module(path, _resolve_module_dir(root, script_dir, path, chosen_dir))

        if (
            saw_dynamic
            and len(modules) == before_count
            and not static_paths
            and not dynamic_entries
        ):
            for path, folder in _walk_fallback_modules(script_dir, excluded):
                add_module(path, folder)

    visit(root_settings)

    for folder_name in ("build-logic", "buildSrc"):
        candidate = root / folder_name
        if candidate.is_dir():
            add_included(candidate, root)

    gradle_dir = root / "gradle"
    if gradle_dir.is_dir():
        for toml in sorted(gradle_dir.glob("*.versions.toml")):
            cat_name = toml.name.removesuffix(".versions.toml")
            catalogs.setdefault(cat_name, toml)

    return SettingsInfo(
        settings_file=root_settings,
        settings_files=tuple(settings_files),
        modules=list(modules.items()),
        included_builds=tuple(included_builds),
        catalogs=catalogs,
        root_name=root_name,
    )


# ---- convention plugins & module build resolution -------------------------------------------


@dataclass
class ConventionPlugin:
    plugin_id: str
    path: Path
    body: str
    build_dir: Path
    scope_dir: Path
    catalogs: CatalogSet


@dataclass
class ResolvedBuild:
    own_text: str
    effective_text: str
    applied_plugins: set[str]
    applied_scripts: tuple[Path, ...]


def extract_applied_plugins(text: str, catalogs: CatalogSet) -> list[str]:
    """Extract plugin IDs applied (not `apply false`) in a Gradle build file or plugin source."""
    active = strip_apply_false(text)
    found: list[str] = []

    def add(pid: str) -> None:
        if pid and pid not in found:
            found.append(pid)

    for pid in PLUGIN_ID_CALL.findall(active):
        add(pid)
    for cat_name, alias in PLUGIN_ALIAS_CALL.findall(active):
        resolved = catalogs.resolve_plugin(alias, cat_name)
        add(resolved or alias)
    for cat_name, alias in PLUGIN_ID_FROM_CATALOG.findall(active):
        resolved = catalogs.resolve_plugin(alias, cat_name)
        add(resolved or alias)
    for pid in APPLY_PLUGIN_CALL.findall(active):
        add(pid)
    for pid in MANAGER_APPLY_STR.findall(active):
        add(pid)
    for match in MANAGER_APPLY_BLOCK.finditer(active):
        end = find_balanced(active, match.end() - 1, "{", "}")
        block = active[match.end() : end]
        for pid in re.findall(r"\bapply\s*\(\s*[\"']([^\"']+)[\"']\s*\)", block):
            add(pid)
    for cat_var, key in CATALOG_PLUGIN_CALL.findall(active):
        cat_hint = cat_var if cat_var in catalogs.by_name else None
        resolved = catalogs.resolve_plugin(key, cat_hint)
        add(resolved or key)
    for kind in KOTLIN_SHORTHAND.findall(active):
        if kind == "kapt":
            add("kotlin-kapt")
        else:
            add(f"org.jetbrains.kotlin.{kind}")
    if "`java-library`" in active:
        add("java-library")
    return found


def expand_catalog_plugins(text: str, catalogs: CatalogSet) -> str:
    """Append resolved plugin IDs for active catalog references so matchers see them."""
    resolved = extract_applied_plugins(text, catalogs)
    if not resolved:
        return text
    return text + "\n" + "\n".join(f'id("{pid}")' for pid in resolved)


def _index_helper_functions(
    source_files_by_path: dict[Path, str],
) -> dict[str, list[tuple[Path, str]]]:
    helpers: dict[str, list[tuple[Path, str]]] = {}
    for path, text in source_files_by_path.items():
        for match in HELPER_FUN.finditer(text):
            name = match.group(1)
            if name in SKIP_HELPER_CALLS:
                continue
            params_end = find_balanced(text, match.end() - 1, "(", ")")
            # Find opening `{` on this function signature (before next top-level declaration).
            search_end = min(len(text), params_end + 250)
            brace = text.find("{", params_end, search_end)
            if brace == -1:
                continue
            body_end = find_balanced(text, brace, "{", "}")
            helpers.setdefault(name, []).append((path, text[brace + 1 : body_end]))
    return helpers


def _expand_helpers(
    body: str, own_path: Path, helpers: dict[str, list[tuple[Path, str]]], depth: int = 2
) -> str:
    """Include bodies of helper functions defined in sibling files of the same build-logic dir."""
    parts = [body]
    seen_funcs: set[tuple[Path, str]] = set()
    frontier = [body]
    for _ in range(depth):
        next_frontier: list[str] = []
        for chunk in frontier:
            for call_name in re.findall(r"\b([a-z]\w*)\s*\(", chunk):
                if call_name in SKIP_HELPER_CALLS or call_name not in helpers:
                    continue
                for helper_path, helper_body in helpers[call_name]:
                    if helper_path == own_path:
                        continue
                    key = (helper_path, call_name)
                    if key in seen_funcs:
                        continue
                    seen_funcs.add(key)
                    parts.append(helper_body)
                    next_frontier.append(helper_body)
        if not next_frontier:
            break
        frontier = next_frontier
    return "\n".join(parts)


def _parse_registered_plugins(build_text: str, catalogs: CatalogSet) -> list[tuple[str, str]]:
    """Parse `gradlePlugin { plugins { ... } }` id -> implementationClass registrations."""
    found: list[tuple[str, str]] = []
    for match in GRADLE_PLUGIN_BLOCK.finditer(build_text):
        end = find_balanced(build_text, match.end() - 1, "{", "}")
        block = build_text[match.end() : end]
        pos = 0
        while pos < len(block):
            brace = block.find("{", pos)
            if brace == -1:
                break
            close = find_balanced(block, brace, "{", "}")
            inner = block[brace + 1 : close]
            if "{" in inner and IMPL_CLASS.search(inner[inner.find("{") :]):
                pos = brace + 1
                continue
            if impl := IMPL_CLASS.search(inner):
                pid = ""
                if reg_cat := REG_ID_CATALOG.search(inner):
                    pid = catalogs.resolve_plugin(reg_cat.group(2), reg_cat.group(1)) or ""
                elif reg_str := REG_ID_STR.search(inner):
                    pid = reg_str.group(1)
                if pid:
                    found.append((pid, impl.group(1)))
            pos = close + 1
    return found


class ConventionIndex:
    """Indexes convention plugins from all included builds and buildSrc."""

    def __init__(
        self,
        root: Path,
        included_builds: tuple[tuple[Path, Path], ...],
        root_catalogs: CatalogSet,
    ) -> None:
        self.root = root
        self.root_catalogs = root_catalogs
        self._by_id: dict[str, list[ConventionPlugin]] = {}
        for build_dir, scope_dir in included_builds:
            self._index_build(build_dir, scope_dir)

    def _index_build(self, build_dir: Path, scope_dir: Path) -> None:
        if not build_dir.is_dir():
            return
        local_decls: dict[str, Path] = {}
        for name in SETTINGS_FILES:
            settings = build_dir / name
            if settings.is_file():
                text = strip_comments(read_text(settings))
                local_decls.update(extract_catalog_declarations(text, build_dir, self.root))
        catalogs = self.root_catalogs.merged_with(load_catalog_set(local_decls))

        class_sources: dict[Path, str] = {}
        build_files: list[Path] = []
        script_plugins: list[Path] = []

        for folder, dirs, files in os.walk(build_dir):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
            current = Path(folder)
            rel_parts = current.relative_to(build_dir).parts
            in_main_src = "src" in rel_parts and "main" in rel_parts
            for name in sorted(files):
                path = current / name
                if name in BUILD_FILES:
                    build_files.append(path)
                elif in_main_src and (name.endswith(".gradle.kts") or name.endswith(".gradle")):
                    script_plugins.append(path)
                elif path.suffix in (".kt", ".java", ".groovy"):
                    class_sources[path] = strip_comments(read_text(path))

        # Style 2: precompiled script plugins (`*.gradle.kts` / `*.gradle` under `src/main/...`).
        for path in script_plugins:
            body = strip_comments(read_text(path))
            stem = path.name
            for suffix in (".gradle.kts", ".gradle"):
                if stem.endswith(suffix):
                    stem = stem[: -len(suffix)]
                    break
            pkg_match = PACKAGE_DECL.search(body)
            pid = f"{pkg_match.group(1)}.{stem}" if pkg_match else stem
            self._register(ConventionPlugin(pid, path, body, build_dir, scope_dir, catalogs))

        # Style 1: registered `Plugin<Project>` classes in `gradlePlugin { ... }`.
        by_fqn: dict[str, tuple[Path, str]] = {}
        by_simple: dict[str, tuple[Path, str]] = {}
        for path, text in class_sources.items():
            pkg_match = PACKAGE_DECL.search(text)
            pkg = pkg_match.group(1) if pkg_match else ""
            for cls in CLASS_DECL.findall(text):
                fqn = f"{pkg}.{cls}" if pkg else cls
                by_fqn.setdefault(fqn, (path, text))
                by_simple.setdefault(cls, (path, text))
        helpers = _index_helper_functions(class_sources)

        for bfile in build_files:
            btext = strip_comments(read_text(bfile))
            for pid, impl_class in _parse_registered_plugins(btext, catalogs):
                target = by_fqn.get(impl_class) or by_simple.get(impl_class.rsplit(".", 1)[-1])
                if target is None:
                    continue
                src_path, src_text = target
                expanded = _expand_helpers(src_text, src_path, helpers)
                self._register(
                    ConventionPlugin(pid, src_path, expanded, build_dir, scope_dir, catalogs)
                )

    def _register(self, plugin: ConventionPlugin) -> None:
        self._by_id.setdefault(plugin.plugin_id, []).append(plugin)

    def lookup(self, plugin_id: str, module_dir: Path) -> ConventionPlugin | None:
        candidates = self._by_id.get(plugin_id)
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]
        resolved_mod = module_dir.resolve()
        enclosing = [
            c
            for c in candidates
            if c.scope_dir == resolved_mod or c.scope_dir in resolved_mod.parents
        ]
        if enclosing:
            return max(enclosing, key=lambda c: len(c.scope_dir.parts))
        return candidates[0]

    def resolve_module(self, module_dir: Path, build_file: Path | None) -> ResolvedBuild:
        own_parts: list[str] = []
        applied_scripts: list[Path] = []
        visited_scripts: set[Path] = set()

        def read_script_tree(path: Path) -> None:
            resolved = path.resolve()
            if resolved in visited_scripts or not resolved.is_file():
                return
            visited_scripts.add(resolved)
            text = strip_comments(read_text(path))
            own_parts.append(text)
            for raw in extract_apply_from(text):
                script = resolve_script_path(raw, base_dir=path.parent, root=self.root)
                if script is not None and script.resolve() not in visited_scripts:
                    applied_scripts.append(script)
                    read_script_tree(script)

        if build_file is not None and build_file.is_file():
            read_script_tree(build_file)

        own_raw = "\n".join(own_parts)
        direct_ids = extract_applied_plugins(own_raw, self.root_catalogs)
        own_text = expand_catalog_plugins(own_raw, self.root_catalogs)

        effective_parts = [own_text]
        all_ids: set[str] = set(direct_ids)
        queue = list(direct_ids)
        visited_plugins: set[str] = set()
        while queue:
            pid = queue.pop(0)
            if pid in visited_plugins:
                continue
            visited_plugins.add(pid)
            plugin = self.lookup(pid, module_dir)
            if plugin is None:
                continue
            nested_ids = extract_applied_plugins(plugin.body, plugin.catalogs)
            effective_parts.append(expand_catalog_plugins(plugin.body, plugin.catalogs))
            for nested in nested_ids:
                all_ids.add(nested)
                if nested not in visited_plugins:
                    queue.append(nested)

        return ResolvedBuild(
            own_text=own_text,
            effective_text="\n".join(effective_parts),
            applied_plugins=all_ids,
            applied_scripts=tuple(applied_scripts),
        )
