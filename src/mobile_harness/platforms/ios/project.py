"""The Xcode project, read from its files without running Xcode.

- Targets, the files each one builds (classic groups or Xcode 16 synchronized folders),
  the targets each one depends on, and a few build settings.
- Shared schemes and test plans: which test targets a scheme can run.
- Local Swift packages, and project generators (XcodeGen, Tuist) whose spec is the
  real source of the project file.
"""

from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..detect import SKIP_DIRS
from . import plist

APP = "com.apple.product-type.application"
UNIT_TEST = "com.apple.product-type.bundle.unit-test"
UI_TEST = "com.apple.product-type.bundle.ui-testing"
SETTINGS_KEPT = (
    "PRODUCT_NAME",
    "PRODUCT_BUNDLE_IDENTIFIER",
    "IPHONEOS_DEPLOYMENT_TARGET",
    "SWIFT_VERSION",
    "TEST_HOST",
    "TEST_TARGET_NAME",
    "INFOPLIST_FILE",
    "SDKROOT",
)
BUILD_PHASES = ("PBXSourcesBuildPhase", "PBXResourcesBuildPhase", "PBXHeadersBuildPhase")
SKIP = SKIP_DIRS | {".build", "xcuserdata", "SourcePackages"}


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


@dataclass
class Target:
    name: str
    product_type: str
    project: str  # the .xcodeproj it lives in, relative to the repository
    files: set[str] = field(default_factory=set)  # members, relative to the repository
    folders: dict[str, set[str]] = field(default_factory=dict)  # synced folder -> excluded
    extra: set[str] = field(default_factory=set)  # files from other targets' synced folders
    depends_on: set[str] = field(default_factory=set)  # target names
    packages: set[str] = field(default_factory=set)  # Swift package product names
    settings: dict[str, str] = field(default_factory=dict)

    @property
    def is_test(self) -> bool:
        return self.product_type in (UNIT_TEST, UI_TEST)

    @property
    def is_ui_test(self) -> bool:
        return self.product_type == UI_TEST

    @property
    def is_app(self) -> bool:
        return self.product_type == APP

    def owns(self, rel: str) -> bool:
        if rel in self.files or rel in self.extra:
            return True
        parts = rel.split("/")
        if any("/".join(parts[:i]) in self.files for i in range(1, len(parts))):
            return True  # inside an asset catalog, a data model or a folder reference
        for folder, excluded in self.folders.items():
            if rel.startswith(folder + "/") and not any(
                rel == ex or rel.startswith(ex + "/") for ex in excluded
            ):
                return True
        return False


@dataclass
class Scheme:
    name: str
    path: str  # the .xcscheme file, relative to the repository
    build: list[str] = field(default_factory=list)
    tests: list[str] = field(default_factory=list)  # test targets it runs
    launch: str | None = None  # the app target it runs


@dataclass
class Package:
    """A local Swift package: its folder, products and test targets."""

    dir: str  # relative to the repository ("" for the root)
    name: str
    products: list[str] = field(default_factory=list)
    tests: list[str] = field(default_factory=list)

    def contains(self, rel: str) -> bool:
        return not self.dir or rel.startswith(self.dir + "/")


@dataclass
class IosProject:
    root: Path
    container: str  # .xcworkspace or .xcodeproj for xcodebuild; "" for a package folder
    projects: list[str] = field(default_factory=list)
    targets: dict[str, Target] = field(default_factory=dict)
    schemes: list[Scheme] = field(default_factory=list)
    packages: list[Package] = field(default_factory=list)
    generator: str | None = None  # xcodegen | tuist
    synced: bool = False  # Xcode 16 synchronized folders: new files join targets by themselves
    problems: list[str] = field(default_factory=list)  # files that could not be read

    def owners(self, rel: str) -> set[str]:
        """The targets that build this file, including the users of a local package."""
        names = {name for name, target in self.targets.items() if target.owns(rel)}
        for package in self.packages:
            if package.contains(rel) and package.dir:
                names |= {
                    name
                    for name, target in self.targets.items()
                    if target.packages & set(package.products)
                }
        return names

    def package_for(self, rel: str) -> Package | None:
        found = [p for p in self.packages if p.contains(rel)]  # the root package holds all
        return max(found, key=lambda p: len(p.dir)) if found else None

    def dependents(self, names: set[str]) -> set[str]:
        """Every target that depends on any of `names`, directly or not."""
        result: set[str] = set()
        frontier = set(names)
        while frontier:
            found = (
                {name for name, target in self.targets.items() if target.depends_on & frontier}
                - result
                - names
            )
            result |= found
            frontier = found
        return result

    def scheme(self, name: str = "") -> Scheme | None:
        if name:
            return next((s for s in self.schemes if s.name == name), None)
        apps = [s for s in self.schemes if s.launch and self.targets.get(s.launch, None)]
        return (apps or self.schemes or [None])[0]

    def scheme_names(self) -> list[str]:
        """Shared schemes, then the schemes Xcode creates for app targets by itself."""
        names = [s.name for s in self.schemes]
        return names + [n for n, t in self.targets.items() if t.is_app and n not in names]

    def apps(self) -> list[Target]:
        return [t for t in self.targets.values() if t.is_app]


# ---- reading project.pbxproj ---------------------------------------------------------


def _rel(root: Path, path: Path) -> str | None:
    relative = os.path.relpath(os.path.normpath(path), root)
    if relative.startswith(".."):
        return None
    return Path(relative).as_posix()


def read_targets(root: Path, xcodeproj: Path) -> tuple[list[Target], bool]:
    """The targets of one .xcodeproj. Raises plist.ParseError for a broken file."""
    data = plist.parse(_read(xcodeproj / "project.pbxproj"))
    if not isinstance(data, dict) or not isinstance(data.get("objects", {}), dict):
        raise plist.ParseError("it is not an Xcode project file")
    objects: dict[str, Any] = data.get("objects", {})
    project = objects.get(data.get("rootObject", ""), {})
    if not isinstance(project, dict):
        project = {}
    project_dir = xcodeproj.parent / project.get("projectDirPath", "")
    project_rel = _rel(root, xcodeproj) or xcodeproj.name

    parents: dict[str, str] = {}
    for oid, obj in objects.items():
        if isinstance(obj, dict):
            for child in obj.get("children", []):
                parents[child] = oid
    paths: dict[str, Path | None] = {}

    def path_of(oid: str, depth: int = 0) -> Path | None:
        if oid in paths:
            return paths[oid]
        obj = objects.get(oid)
        if not isinstance(obj, dict) or depth > 64:
            return None
        tree = obj.get("sourceTree", "<group>")
        own = obj.get("path", "")
        if tree == "<group>":
            parent = parents.get(oid)
            base = path_of(parent, depth + 1) if parent else project_dir
            result = None if base is None else (base / own if own else base)
        elif tree == "SOURCE_ROOT":
            result = project_dir / own
        elif tree == "<absolute>":
            result = Path(own)
        else:  # SDKROOT, BUILT_PRODUCTS_DIR, DEVELOPER_DIR: not in the repository
            result = None
        paths[oid] = result
        return result

    def members(oid: str) -> set[str]:
        """A file reference, or every file of a localized or versioned group."""
        obj = objects.get(oid, {})
        found = set()
        # A localized group has no path of its own: only its children are files.
        if obj.get("path") and (path := path_of(oid)) is not None and (rel := _rel(root, path)):
            found.add(rel)
        for child in obj.get("children", []) if obj.get("isa") != "PBXGroup" else []:
            found |= members(child)
        return found

    def settings_of(list_id: str) -> dict[str, str]:
        configs = [
            objects.get(c, {}) for c in objects.get(list_id, {}).get("buildConfigurations", [])
        ]
        chosen = next(
            (c for c in configs if c.get("name") == "Debug"), configs[0] if configs else {}
        )
        raw = chosen.get("buildSettings", {})
        return {k: str(v) for k, v in raw.items() if k in SETTINGS_KEPT and isinstance(v, str)}

    project_settings = settings_of(project.get("buildConfigurationList", ""))
    targets: dict[str, Target] = {}
    exceptions: list[tuple[str, str, list[str]]] = []  # synced folder, target id, paths
    synced = False
    for oid, obj in objects.items():
        if not isinstance(obj, dict) or obj.get("isa") not in (
            "PBXNativeTarget",
            "PBXAggregateTarget",
            "PBXLegacyTarget",
        ):
            continue
        target = Target(
            name=obj.get("name", oid),
            product_type=obj.get("productType", ""),
            project=project_rel,
            settings={**project_settings, **settings_of(obj.get("buildConfigurationList", ""))},
        )
        for phase_id in obj.get("buildPhases", []):
            phase = objects.get(phase_id, {})
            for build_id in phase.get("files", []) if phase.get("isa") in BUILD_PHASES else []:
                build = objects.get(build_id, {})
                if ref := build.get("fileRef"):
                    target.files |= members(ref)
        for phase_id in obj.get("buildPhases", []):
            for build_id in objects.get(phase_id, {}).get("files", []):
                product = objects.get(objects.get(build_id, {}).get("productRef", ""), {})
                if name := product.get("productName"):
                    target.packages.add(name)
        for product_id in obj.get("packageProductDependencies", []):
            if name := objects.get(product_id, {}).get("productName"):
                target.packages.add(name)
        for group_id in obj.get("fileSystemSynchronizedGroups", []):
            synced = True
            folder = path_of(group_id)
            rel = _rel(root, folder) if folder is not None else None
            if rel is None:
                continue
            target.folders.setdefault(rel, set())
            for exception_id in objects.get(group_id, {}).get("exceptions", []):
                exception = objects.get(exception_id, {})
                listed = exception.get("membershipExceptions", [])
                if exception.get("target") and listed:
                    exceptions.append((rel, exception["target"], listed))
        for dependency_id in obj.get("dependencies", []):
            dependency = objects.get(dependency_id, {})
            other = objects.get(dependency.get("target", ""))
            proxy = objects.get(dependency.get("targetProxy", ""), {})
            name = (other or {}).get("name") or objects.get(
                proxy.get("remoteGlobalIDString", ""), {}
            ).get("name")
            name = name or proxy.get("remoteInfo")
            if name:
                target.depends_on.add(name)
        targets[oid] = target

    # A membership exception flips the default: out of the folder's own target, or into
    # a target that does not own the folder.
    for folder, target_id, listed in exceptions:
        target = targets.get(target_id)
        if target is None:
            continue
        files = {f"{folder}/{item}".rstrip("/") for item in listed}
        if folder in target.folders:
            target.folders[folder] |= files
        else:
            target.extra |= files

    by_product = {t.settings.get("PRODUCT_NAME", t.name): t.name for t in targets.values()}
    for target in targets.values():
        host = re.search(r"/([^/]+)\.app/", target.settings.get("TEST_HOST", ""))
        if host:
            target.depends_on.add(by_product.get(host.group(1), host.group(1)))
        if ui_host := target.settings.get("TEST_TARGET_NAME"):
            target.depends_on.add(ui_host)
        if target.settings.get("PRODUCT_NAME") == "$(TARGET_NAME)":
            target.settings["PRODUCT_NAME"] = target.name
    return list(targets.values()), synced


# ---- schemes and test plans ------------------------------------------------------------


def _container_path(reference: str, base: Path) -> Path:
    kind, _, rest = reference.partition(":")
    if kind == "absolute":
        return Path(rest)
    return base / rest


def read_scheme(root: Path, path: Path) -> Scheme | None:
    try:
        tree = ET.parse(path)
    except (ET.ParseError, OSError):
        return None
    node = tree.getroot()
    scheme = Scheme(path.stem, _rel(root, path) or path.name)

    def names(xpath: str) -> list[str]:
        return [
            ref.get("BlueprintName", "") for ref in node.iterfind(xpath) if ref.get("BlueprintName")
        ]

    scheme.build = names("./BuildAction/BuildActionEntries/BuildActionEntry/BuildableReference")
    for testable in node.iterfind("./TestAction/Testables/TestableReference"):
        ref = testable.find("BuildableReference")
        if testable.get("skipped", "NO") != "YES" and ref is not None and ref.get("BlueprintName"):
            scheme.tests.append(ref.get("BlueprintName", ""))
    plans = list(node.iterfind("./TestAction/TestPlans/TestPlanReference"))
    plan = next((p for p in plans if p.get("default") == "YES"), plans[0] if plans else None)
    if plan is not None and plan.get("reference"):
        # "container:" paths start in the folder that holds the project or workspace.
        holder = next(
            (p for p in path.parents if p.suffix in (".xcodeproj", ".xcworkspace")), path.parent
        )
        planned = read_test_plan(_container_path(plan.get("reference", ""), holder.parent))
        scheme.tests += [t for t in planned if t not in scheme.tests]
    launch = names("./LaunchAction/BuildableProductRunnable/BuildableReference")
    scheme.launch = launch[0] if launch else None
    return scheme


def read_test_plan(path: Path) -> list[str]:
    try:
        data = json.loads(_read(path) or "{}")
    except ValueError:
        return []
    return [
        item.get("target", {}).get("name", "")
        for item in data.get("testTargets", [])
        if item.get("enabled", True) and item.get("target", {}).get("name")
    ]


def _scheme_files(container: Path) -> list[Path]:
    shared = sorted((container / "xcshareddata" / "xcschemes").glob("*.xcscheme"))
    personal = sorted(container.glob("xcuserdata/*.xcuserdatad/xcschemes/*.xcscheme"))
    return shared + personal


# ---- packages and generators ---------------------------------------------------------------


def read_package(root: Path, manifest: Path) -> Package:
    text = _read(manifest)
    name = re.search(r"Package\(\s*name:\s*\"([^\"]+)\"", text)
    folder = _rel(root, manifest.parent) or ""
    return Package(
        dir="" if folder == "." else folder,
        name=name.group(1) if name else manifest.parent.name,
        products=re.findall(r"\.library\(\s*name:\s*\"([^\"]+)\"", text),
        tests=re.findall(r"\.testTarget\(\s*name:\s*\"([^\"]+)\"", text),
    )


def generator(root: Path) -> str | None:
    if (root / "project.yml").exists() or (root / "project.yaml").exists():
        return "xcodegen"
    if any((root / name).exists() for name in ("Project.swift", "Workspace.swift", "Tuist")):
        return "tuist"
    return None


def _find(root: Path, suffix: str, max_depth: int = 3) -> list[Path]:
    found: list[Path] = []
    for folder, dirs, _files in os.walk(root):
        depth = len(Path(folder).relative_to(root).parts)
        keep = []
        for name in sorted(dirs):
            if name.endswith(suffix):
                found.append(Path(folder) / name)
            elif (
                name not in SKIP
                and not name.startswith(".")
                and not name.endswith(
                    (".xcodeproj", ".xcworkspace", ".xcassets", ".lproj", ".bundle", ".framework")
                )
            ):
                keep.append(name)
        dirs[:] = keep if depth < max_depth else []
    return found


def _workspace_projects(workspace: Path) -> list[Path]:
    try:
        tree = ET.parse(workspace / "contents.xcworkspacedata")
    except (ET.ParseError, OSError):
        return []
    found = []
    for ref in tree.getroot().iter("FileRef"):
        location = ref.get("location", "")
        if location.endswith(".xcodeproj"):
            found.append(_container_path(location, workspace.parent))
    return found


def _manifests(root: Path) -> list[Path]:
    found = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in SKIP
            and d != "Carthage"
            and not d.startswith(".")
            and not d.endswith((".xcodeproj", ".xcworkspace", ".xcassets", ".lproj"))
        )
        if "Package.swift" in files:
            found.append(Path(folder) / "Package.swift")
    return found


def load(root: Path) -> IosProject | None:
    """The iOS project in this repository, or None if there is none."""
    workspaces = [w for w in _find(root, ".xcworkspace") if "Pods" not in w.parts]
    projects = [p for p in _find(root, ".xcodeproj") if "Pods" not in p.parts]
    manifests = _manifests(root)
    if not workspaces and not projects and not manifests:
        return None
    container = workspaces[0] if workspaces else (projects[0] if projects else None)
    result = IosProject(
        root=root,
        container=(_rel(root, container) or "") if container else "",
        generator=generator(root),
    )
    if workspaces:
        listed = [p for p in _workspace_projects(workspaces[0]) if p.exists()]
        projects = [p for p in listed if "Pods" not in p.parts] or projects
    for xcodeproj in projects:
        rel = _rel(root, xcodeproj) or xcodeproj.name
        result.projects.append(rel)
        try:
            targets, synced = read_targets(root, xcodeproj)
        except plist.ParseError as exc:
            result.problems.append(f"{rel}/project.pbxproj could not be read: {exc}")
            continue
        result.synced = result.synced or synced
        for target in targets:
            result.targets.setdefault(target.name, target)
    containers = ([workspaces[0]] if workspaces else []) + projects
    seen: set[str] = set()
    for holder in containers:
        for path in _scheme_files(holder):
            scheme = read_scheme(root, path)
            if scheme is not None and scheme.name not in seen:
                seen.add(scheme.name)
                result.schemes.append(scheme)
    result.packages = [read_package(root, m) for m in manifests]
    return result
