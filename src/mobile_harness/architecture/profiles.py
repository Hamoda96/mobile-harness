"""Architecture profiles: how new code should be shaped, for each platform.

Each profile is a Markdown file, `profiles/<platform>/<id>.md`, with TOML front matter
between `+++` lines and three sections: Folders, Rules for agents, and How the scan
recognizes it. The rules are what the Planner, Implementer and QA read.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import Any

PLATFORMS = ("android", "kmp", "ios", "flutter", "react-native")
LABEL = {
    "android": "Android",
    "kmp": "Kotlin Multiplatform",
    "ios": "iOS",
    "flutter": "Flutter",
    "react-native": "React Native",
}
# Not a profile: keep following the project's own pattern for new code.
EXISTING = "existing"
REQUIRED = ("id", "platform", "name", "summary", "fits", "recommended", "order", "sources")


@dataclass(frozen=True)
class Profile:
    id: str
    platform: str
    name: str
    summary: str
    fits: str
    recommended: bool
    order: int
    sources: tuple[str, ...]
    checked: str
    body: str

    @property
    def key(self) -> str:
        return f"{self.platform}/{self.id}"

    def section(self, title: str) -> str:
        """The text under `## <title>`, up to the next `## ` heading."""
        marker = f"## {title}\n"
        if marker not in self.body:
            return ""
        rest = self.body.split(marker, 1)[1]
        return rest.split("\n## ", 1)[0].strip()

    def rules(self) -> list[str]:
        return [
            line[2:].strip()
            for line in self.section("Rules for agents").splitlines()
            if line.startswith("- ")
        ]


def parse(text: str) -> tuple[dict[str, Any], str]:
    """Split `+++` TOML front matter from the Markdown body."""
    text = text.replace("\r\n", "\n")
    if not text.startswith("+++\n"):
        raise ValueError("a profile starts with +++ front matter")
    end = text.find("\n+++\n", 3)
    if end < 0:
        raise ValueError("the front matter has no closing +++")
    return tomllib.loads(text[4:end]), text[end + 5 :].lstrip("\n")


def _profile(meta: dict[str, Any], body: str) -> Profile:
    missing = [key for key in REQUIRED if key not in meta]
    if missing:
        raise ValueError(f"profile front matter is missing: {', '.join(missing)}")
    return Profile(
        id=str(meta["id"]),
        platform=str(meta["platform"]),
        name=str(meta["name"]),
        summary=str(meta["summary"]),
        fits=str(meta["fits"]),
        recommended=bool(meta["recommended"]),
        order=int(meta["order"]),
        sources=tuple(str(s) for s in meta["sources"]),
        checked=str(meta.get("checked", "")),
        body=body,
    )


@cache
def all_profiles() -> tuple[Profile, ...]:
    folder = resources.files("mobile_harness.architecture").joinpath("profiles")
    found = []
    for platform_dir in folder.iterdir():
        if not platform_dir.is_dir():
            continue
        for item in platform_dir.iterdir():
            if item.name.endswith(".md"):
                found.append(_profile(*parse(item.read_text(encoding="utf-8"))))
    return tuple(
        sorted(
            found,
            key=lambda p: (
                PLATFORMS.index(p.platform) if p.platform in PLATFORMS else 99,
                p.order,
            ),
        )
    )


def for_platform(platform: str) -> list[Profile]:
    return [p for p in all_profiles() if p.platform == platform]


def get(platform: str, profile_id: str) -> Profile | None:
    return next((p for p in for_platform(platform) if p.id == profile_id), None)


def recommended(platform: str) -> Profile | None:
    options = for_platform(platform)
    return next((p for p in options if p.recommended), options[0] if options else None)


def chosen(cfg: dict[str, Any]) -> dict[str, str]:
    """The user's choices from the project config: platform -> profile id or EXISTING."""
    table = cfg.get("architecture") or {}
    return {
        platform: str(value)
        for platform, value in table.items()
        if platform in PLATFORMS and isinstance(value, str) and value
    }


def problems(cfg: dict[str, Any]) -> list[str]:
    """Config problems in the architecture table, for `config.validate`."""
    found = []
    for platform, value in (cfg.get("architecture") or {}).items():
        if platform not in PLATFORMS:
            found.append(f"architecture.{platform}: unknown platform")
            continue
        ids = [p.id for p in for_platform(platform)]
        if value != EXISTING and value not in ids:
            found.append(f"architecture.{platform} must be one of: {', '.join([*ids, EXISTING])}")
    return found


def rules_text(cfg: dict[str, Any], platforms: list[str] | None = None) -> str:
    """The architecture section for agent prompts, built from the chosen profiles."""
    picks = chosen(cfg)
    order = [p for p in (platforms or PLATFORMS) if p in picks]
    order += [p for p in picks if p not in order]
    blocks = []
    for platform in order:
        value = picks[platform]
        if value == EXISTING:
            blocks.append(
                f"### {LABEL[platform]}: the project's own pattern\n"
                "- Follow the pattern of the nearest existing screens. There is no profile "
                "for it."
            )
            continue
        profile = get(platform, value)
        if profile is not None:
            blocks.append(
                f"### {LABEL[platform]}: {profile.name}\n"
                + "\n".join(f"- {rule}" for rule in profile.rules())
            )
    if not blocks:
        return ""
    return (
        "\n\n".join(blocks)
        + "\n\nThese apply to new code. Existing code keeps its own style; do not refactor "
        "it unless the task asks."
    )


def names(cfg: dict[str, Any]) -> str:
    """One line: the chosen profile per platform, for the Lead and reports."""
    parts = []
    for platform, value in chosen(cfg).items():
        profile = get(platform, value)
        label = profile.name if profile else "the project's own pattern"
        parts.append(f"{LABEL[platform]}: {label}")
    return "; ".join(parts)
