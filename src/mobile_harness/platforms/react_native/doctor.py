"""React Native doctor: Node, installed packages, the tools the checks use, and pods.

Most "the agent broke the React Native build" reports are the machine: a different Node
than the project asks for, packages never installed, or pods out of date.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from ... import proc
from ..android.doctor import Check
from ..ios import simulator
from .project import load, node, node_modules, package_version, satisfies, wanted_node

INSTALL = {"npm": "npm ci", "yarn": "yarn install", "pnpm": "pnpm install", "bun": "bun install"}


def run(root: Path, cfg: dict[str, Any] | None = None) -> list[Check]:
    project = load(root)
    if project is None:
        return []
    found = node()
    if found is None:
        return [
            Check("Node.js", False, "node was not found", "Install Node.js LTS: https://nodejs.org")
        ]
    out = proc.run([found, "--version"], timeout=30)
    have = out.stdout.strip().removeprefix("v") if out.ok else ""
    wanted = wanted_node(root)
    checks: list[Check] = []
    fits = satisfies(have, wanted) if have and wanted else True
    if fits is False:
        checks.append(
            Check(
                "Node.js",
                False,
                f"Node {have}, but the project asks for {wanted}",
                f"Install Node {wanted} (for example with nvm: nvm install {wanted})",
            )
        )
    else:
        checks.append(Check("Node.js", True, f"Node {have or 'found'}"))
    if project.manager != "npm" and shutil.which(project.manager) is None:
        checks.append(
            Check(
                "Package manager",
                False,
                f"the lock file is {project.manager}'s, and {project.manager} was not found",
                "Run: corepack enable"
                if project.manager in ("yarn", "pnpm")
                else f"Install {project.manager}",
            )
        )
    install = INSTALL.get(project.manager, "npm ci")
    if project.pnp:
        checks.append(
            Check(
                "JavaScript packages",
                None,
                "Yarn Plug'n'Play: the checks need a node_modules folder",
                "Add `nodeLinker: node-modules` to .yarnrc.yml, then run: yarn install",
            )
        )
    elif node_modules(root) is None:
        checks.append(Check("JavaScript packages", False, "not installed", f"Run: {install}"))
    else:
        tools = [
            f"{label} {version}"
            for label, name, wanted_tool in (
                ("TypeScript", "typescript", project.typescript),
                ("ESLint", "eslint", project.eslint),
                ("Prettier", "prettier", project.prettier),
                ("Jest", "jest", project.jest),
            )
            if wanted_tool and (version := package_version(root, name))
        ]
        missing = [
            label
            for label, name, wanted_tool in (
                ("TypeScript", "typescript", project.typescript),
                ("ESLint", "eslint", project.eslint),
                ("Prettier", "prettier", project.prettier),
                ("Jest", "jest", project.jest),
            )
            if wanted_tool and not package_version(root, name)
        ]
        detail = f"installed; checks use {', '.join(tools)}" if tools else "installed"
        checks.append(Check("JavaScript packages", True, detail))
        if missing:
            checks.append(
                Check(
                    "JavaScript tools",
                    None,
                    f"set up but not installed: {', '.join(missing)}",
                    f"Run: {install}",
                )
            )
    if project.expo:
        version = package_version(root, "expo")
        how = (
            "android/ and ios/ come from `expo prebuild`"
            if project.cng
            else "native folders are in the repository"
        )
        checks.append(Check("Expo", True, f"Expo {version or '(not installed)'}; {how}"))
    if project.ios and (root / "ios" / "Podfile").is_file() and simulator.on_mac():
        lock = root / "ios" / "Podfile.lock"
        manifest = root / "ios" / "Pods" / "Manifest.lock"
        if not manifest.is_file():
            checks.append(Check("CocoaPods", False, "pods not installed", "Run: npx pod-install"))
        elif lock.is_file() and lock.read_bytes() != manifest.read_bytes():
            checks.append(
                Check("CocoaPods", None, "pods differ from Podfile.lock", "Run: npx pod-install")
            )
        else:
            checks.append(Check("CocoaPods", True, "pods installed"))
    return checks
