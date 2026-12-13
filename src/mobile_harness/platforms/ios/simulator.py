"""iOS simulators through `xcrun simctl`: which ones exist, and which one checks use."""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass

from ... import proc


@dataclass
class Simulator:
    udid: str
    name: str
    runtime: str  # "iOS 26.0"
    state: str  # Booted | Shutdown

    @property
    def version(self) -> tuple[int, ...]:
        return tuple(int(n) for n in re.findall(r"\d+", self.runtime))

    @property
    def label(self) -> str:
        return f"{self.name} ({self.runtime})"


def on_mac() -> bool:
    return sys.platform == "darwin"


def parse(text: str) -> list[Simulator]:
    """`xcrun simctl list devices available --json`, iOS runtimes only."""
    try:
        data = json.loads(text or "{}")
    except ValueError:
        return []
    found = []
    for runtime, devices in data.get("devices", {}).items():
        match = re.search(r"SimRuntime\.iOS-([\d-]+)$", runtime)
        if not match or not isinstance(devices, list):
            continue
        label = "iOS " + match.group(1).replace("-", ".")
        for device in devices:
            if device.get("isAvailable", True) and device.get("udid"):
                found.append(
                    Simulator(
                        device["udid"], device.get("name", ""), label, device.get("state", "")
                    )
                )
    return found


def available() -> list[Simulator]:
    out = proc.run(["xcrun", "simctl", "list", "devices", "available", "--json"], timeout=60)
    return parse(out.stdout) if out.ok else []


def choose(simulators: list[Simulator], wanted: str = "") -> Simulator | None:
    """The configured simulator (a name or a UDID), else an iPhone on the newest iOS."""
    ordered = sorted(simulators, key=lambda s: s.version, reverse=True)
    if wanted:
        return next((s for s in ordered if wanted in (s.udid, s.name, s.label)), None)
    booted = [s for s in ordered if s.state == "Booted" and s.name.startswith("iPhone")]
    if booted:
        return booted[0]
    phones = [s for s in ordered if s.name.startswith("iPhone")]
    if not phones:
        return ordered[0] if ordered else None
    newest = phones[0].version
    same = [s for s in phones if s.version == newest]
    # Prefer the plain model ("iPhone 17") over Pro, Max, Plus or e variants.
    return min(same, key=lambda s: (len(s.name), s.name))


def destination(simulator: Simulator | str) -> str:
    """xcodebuild's -destination for a simulator (or its UDID)."""
    udid = simulator if isinstance(simulator, str) else simulator.udid
    return f"platform=iOS Simulator,id={udid}"
