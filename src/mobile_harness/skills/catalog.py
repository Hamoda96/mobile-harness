"""The curated agent skills: official or well-known sources only.

Each skill is pinned to a commit the maintainers reviewed, and to the hash of the files the
installer writes (the `computedHash` of `skills-lock.json`). A new pin comes only with a
new mobile-harness version, after a new review.

Tiers: "core" is recommended whenever its platform is in the project; "detected" is
recommended when the project uses what it is about; "optional" is only listed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..sources import Sources


@dataclass(frozen=True)
class Source:
    repo: str  # owner/name on GitHub
    commit: str  # the reviewed commit
    license: str
    publisher: str

    @property
    def url(self) -> str:
        return f"https://github.com/{self.repo}"


@dataclass(frozen=True)
class Skill:
    name: str  # its folder in .agents/skills
    source: Source
    path: str  # its folder in the source repository
    hash: str  # computedHash of the reviewed files
    platforms: tuple[str, ...]
    tier: str  # core, detected or optional
    about: str  # what it helps with, in plain words
    roles: tuple[str, ...] = ("implementer", "qa")
    when: tuple[str, ...] = ()  # project facts that make a detected skill fit (all of them)
    notes: str = ""  # scripts, or steps the team rules do not allow

    @property
    def label(self) -> str:
        return f"{self.name} ({self.source.publisher}, {self.source.license})"


ANDROID = Source(
    "android/skills", "3b5552aefa4cdf0fe5996a002ff4dea7f0e14fe9", "Apache-2.0", "Google"
)
KOTLIN = Source(
    "Kotlin/kotlin-agent-skills",
    "698af2dc51df8052a29284f14e6494805c23989d",
    "Apache-2.0",
    "JetBrains",
)
SWIFTUI = Source(
    "twostraws/SwiftUI-Agent-Skill",
    "f2920b63995263f57b3e198674e89a602efba6d2",
    "MIT",
    "Paul Hudson",
)
CONCURRENCY = Source(
    "twostraws/Swift-Concurrency-Agent-Skill",
    "bee3f69ba17142da148d3c5406f148ed62592b69",
    "MIT",
    "Paul Hudson",
)
TESTING = Source(
    "twostraws/Swift-Testing-Agent-Skill",
    "2d6bba14a3c8bf3694f218b92fffe617c41ae43e",
    "MIT",
    "Paul Hudson",
)
SWIFTDATA = Source(
    "twostraws/SwiftData-Agent-Skill",
    "8051f177a0076e7fd45bdf4ee687b070ba58fdc6",
    "MIT",
    "Paul Hudson",
)
CAVEMAN = Source(
    "JuliusBrussee/caveman",
    "35c0b3066f039a5e49f07faec2585270da15e37f",  # v5.1.0
    "Apache-2.0",
    "Julius Brussee",
)

UPGRADE = ("planner", "implementer")
REVIEW = ("planner", "qa")
KMP = ("kmp",)
EVERY_PLATFORM = ("android", "ios", "kmp", "flutter", "react-native")
LEAD = ("lead",)  # the Lead's own chat with you, not the team's work

SKILLS: tuple[Skill, ...] = (
    # ---- every platform --------------------------------------------------------------------
    Skill(
        "caveman",
        CAVEMAN,
        "skills/caveman",
        "b51af74aacdadbc3c2d6bb79f05db58dc521854b87f7ffabd48faf286a81ed31",
        EVERY_PLATFORM,
        "core",
        "short chat replies from the Lead: the answer first, every fact kept, in your language",
        roles=LEAD,
        notes="Only the skill, which is plain text. Caveman's own installer also adds a proxy "
        "and usage statistics; mobile-harness does not install them.",
    ),
    # ---- Android ------------------------------------------------------------------------
    Skill(
        "testing-setup",
        ANDROID,
        "testing/testing-setup",
        "f60401e3bdc4d03315fa44f0f15325892b6dbbaba9128a755fd706324b381fde",
        ("android",),
        "core",
        "a testing strategy and test setup for Android apps",
    ),
    Skill(
        "jetpack-compose-performance",
        ANDROID,
        "jetpack-compose/jetpack-compose-performance",
        "22e1854b3bd77e3619c1ccc72137bc13b338b474839e8e81409707933411b61a",
        ("android",),
        "detected",
        "finding and fixing slow Jetpack Compose code",
        when=("compose",),
    ),
    Skill(
        "navigation-3",
        ANDROID,
        "navigation/navigation-3",
        "4c3b8c6b720e3d6d5f79c132d5f7ce5090c9f3c47f3af3b36d183e3a44ce9dc6",
        ("android",),
        "detected",
        "Jetpack Navigation 3: setup, migration and recipes",
        roles=UPGRADE,
        when=("navigation3",),
    ),
    Skill(
        "migrate-xml-views-to-jetpack-compose",
        ANDROID,
        "jetpack-compose/migration/migrate-xml-views-to-jetpack-compose",
        "97d7b69527e2bf29d1cfead1c1f0c328d3fd2fda0def33acef8233d33dc1dee1",
        ("android",),
        "detected",
        "moving XML screens to Jetpack Compose step by step",
        roles=UPGRADE,
        when=("compose", "views"),
    ),
    Skill(
        "agp-9-upgrade",
        ANDROID,
        "build-system/agp/agp-9-upgrade",
        "e33a0b5e6be42e8e447d036dba94f075ef43115a4c1e43697cac0f95e409013c",
        ("android",),
        "detected",
        "upgrading to Android Gradle Plugin 9",
        roles=UPGRADE,
        when=("agp-before-9",),
    ),
    Skill(
        "edge-to-edge",
        ANDROID,
        "system/edge-to-edge",
        "954c391ab845f97ce160c04c3944d6c6da3c7ad0385970353b314ee2a3aabea2",
        ("android",),
        "optional",
        "edge-to-edge screens in Compose",
    ),
    Skill(
        "adaptive",
        ANDROID,
        "jetpack-compose/adaptive",
        "cfc0db7e9da48efb0b41abd7630afeb45d06eb27bdcdc1f017231634c72a00af",
        ("android",),
        "optional",
        "layouts that adapt to tablets, foldables and large screens",
    ),
    Skill(
        "anr-audit-and-fix",
        ANDROID,
        "performance/anr-audit-and-fix",
        "ab13efcb3b7816b3a0bcbe54245383c85973c87173cb60f3087ee31f2619a54e",
        ("android",),
        "optional",
        "finding and fixing ANRs (the app not responding)",
    ),
    Skill(
        "r8-analyzer",
        ANDROID,
        "performance/r8-analyzer",
        "03372fba218bfe4facc6672e2a866d08da686020749aed64142bd6b152f80a5b",
        ("android",),
        "optional",
        "cleaning up R8 keep rules",
        roles=UPGRADE,
        notes="It has Python scripts and asks to install protobuf with pip; the guard asks "
        "you before any install.",
    ),
    Skill(
        "android-permissions-security",
        ANDROID,
        "security/android-permissions-security",
        "73ff0b9f52fbd60e6a52f75854bc253b6da2bcf2bca538daec9529731b4a5588",
        ("android",),
        "optional",
        "reviewing permissions and exported components",
        roles=REVIEW,
    ),
    Skill(
        "android-intent-security",
        ANDROID,
        "security/android-intent-security",
        "738b7a14d74465136295428dd39ab72e52558d14448aa696d3ba7f623ffa3e9d",
        ("android",),
        "optional",
        "reviewing intents and components for security holes",
        roles=REVIEW,
    ),
    Skill(
        "play-policy-insights",
        ANDROID,
        "play/play-policy-insights",
        "4c86f15e9147f2227073d0bea8098432a7c0973f3428675d43bfc8c321f44e3e",
        ("android",),
        "optional",
        "checking the app against Google Play policies before a release",
        roles=REVIEW,
        notes="It has Python scripts; one reads the app's Play Store page from the web.",
    ),
    Skill(
        "android-cli",
        ANDROID,
        "devtools/android-cli",
        "586086f79fbf2588d135c962618fee51a93bf96c68430d60acf196e18fb78288",
        ("android",),
        "optional",
        "using Google's Android CLI (`android docs`, emulators, running the app)",
        roles=("planner", "implementer", "qa"),
        notes="It shows how to install the Android CLI with `curl | bash`; the guard blocks "
        "that, so install the CLI yourself first.",
    ),
    # ---- iOS ----------------------------------------------------------------------------
    Skill(
        "swift-concurrency-pro",
        CONCURRENCY,
        "swift-concurrency-pro",
        "7114b0d918f5fe384bb357c9887790a167670fe5fbd3b0d837ca75a4ef9ae9bd",
        ("ios",),
        "core",
        "correct, modern Swift concurrency (async/await, actors, tasks)",
    ),
    Skill(
        "swiftui-pro",
        SWIFTUI,
        "swiftui-pro",
        "5ae476da16f2b0af60385b856cdcb121a4f4675ddc06c27e81259f12e987aeb1",
        ("ios",),
        "detected",
        "modern, fast and maintainable SwiftUI",
        when=("swiftui",),
    ),
    Skill(
        "swift-testing-pro",
        TESTING,
        "swift-testing-pro",
        "9b4907e1b8fe535b8626a2bf40e7b2857d76f61cec9b2e112e186f62d4a05e20",
        ("ios",),
        "detected",
        "writing and reviewing Swift Testing tests",
        when=("swift-testing",),
    ),
    Skill(
        "swiftdata-pro",
        SWIFTDATA,
        "swiftdata-pro",
        "c99efc1e8706bd0fbbfd9c6e9ee6e54466288a3038af8456a676a676ca163035",
        ("ios",),
        "detected",
        "SwiftData models, queries and migrations",
        when=("swiftdata",),
    ),
    # ---- Kotlin Multiplatform -----------------------------------------------------------
    Skill(
        "kotlin-tooling-agp9-migration",
        KOTLIN,
        "skills/kotlin-tooling-agp9-migration",
        "c5f205c9d223b1711e81e2dd3b56d02d24894507466582f987ded45ffd9a3d19",
        KMP,
        "detected",
        "moving a Kotlin Multiplatform project to Android Gradle Plugin 9",
        roles=UPGRADE,
        when=("agp-before-9",),
        notes="It has a shell script that reads the build files.",
    ),
    Skill(
        "kotlin-tooling-native-build-performance",
        KOTLIN,
        "skills/kotlin-tooling-native-build-performance",
        "1dda3f7c49311cef92e3a16df3d0592649c6ed72d0754c8dc7aa57fd0f8e77c1",
        KMP,
        "optional",
        "faster Kotlin/Native builds for the iOS framework",
        roles=UPGRADE,
        notes="It has a shell script that reads the build setup.",
    ),
    Skill(
        "kotlin-tooling-cocoapods-spm-migration",
        KOTLIN,
        "skills/kotlin-tooling-cocoapods-spm-migration",
        "a901aa19b813f356e950deff998051c6c5216a19bdfd9267d8fb1a3283c79d4a",
        KMP,
        "optional",
        "moving the shared framework from CocoaPods to Swift Package Manager",
        roles=UPGRADE,
        notes="Some steps edit project.pbxproj or delete the Pods folder. The guard blocks "
        "them, so you do those steps in Xcode.",
    ),
    Skill(
        "kotlin-native-swift-export-migration",
        KOTLIN,
        "skills/kotlin-native-swift-export-migration",
        "a52eaa5833dd50eacb8eeb33dc68ac298e0913874e66c7c37ab6d163b4f10cb9",
        KMP,
        "optional",
        "moving from the Objective-C export to Swift export",
        roles=UPGRADE,
        notes="It has shell and Swift scripts, and one of them edits project.pbxproj, which "
        "the guard blocks.",
    ),
    Skill(
        "kotlin-tooling-java-to-kotlin",
        KOTLIN,
        "skills/kotlin-tooling-java-to-kotlin",
        "b3d737fa5ac816428e240a84cc2ac2b19d406ffece09ece8e7cf0618881de466",
        ("android", "kmp"),
        "optional",
        "converting Java files to Kotlin",
        roles=UPGRADE,
        notes="It tells the agent to commit each step; the team rules win (no commits "
        "during a task).",
    ),
)

BY_NAME = {skill.name: skill for skill in SKILLS}


# ---- what fits a project --------------------------------------------------------------------

AGP = re.compile(
    r"com\.android\.tools\.build:gradle:(\d+)|^\s*agp\s*=\s*\"(\d+)|"
    r"id\s*\(?\s*[\"']com\.android\.(?:application|library)[\"']\s*\)?\s*version\s*[\"'](\d+)",
    re.M,
)
COMPOSE = re.compile(r"androidx\.compose|compose-bom|kotlin\.plugin\.compose|compose\s*=\s*true")
COCOAPODS = re.compile(r"native\.cocoapods|kotlinCocoapods|kotlin\(\"native\.cocoapods\"\)")


def facts(root: Path, platforms: list[str], sources: Sources | None = None) -> set[str]:
    """What the project uses, for the detected skills. Reads files only; runs nothing."""
    sources = sources or Sources(root)
    found: set[str] = set()
    if {"android", "kmp"} & set(platforms):
        build = "\n".join(f.text for f in sources.files("build.gradle.kts", "build.gradle"))
        build += "\n" + "\n".join(f.text for f in sources.files(".versions.toml"))
        if COMPOSE.search(build):
            found.add("compose")
        if "androidx.navigation3" in build or "navigation3" in build:
            found.add("navigation3")
        majors = [int(next(g for g in m.groups() if g)) for m in AGP.finditer(build)]
        if majors and min(majors) < 9:
            found.add("agp-before-9")
        if COCOAPODS.search(build):
            found.add("cocoapods")
        if any("/res/layout" in rel for rel in sources.paths(".xml")):
            found.add("views")
        if sources.main(".java"):
            found.add("java")
    if "ios" in platforms:
        swift = sources.files(".swift")
        if any("import SwiftUI" in f.text for f in swift):
            found.add("swiftui")
        if any("import SwiftData" in f.text for f in swift):
            found.add("swiftdata")
        if any("import Testing" in f.text for f in swift):
            found.add("swift-testing")
    return found


def for_platforms(platforms: list[str]) -> list[Skill]:
    return [s for s in SKILLS if set(s.platforms) & set(platforms)]


def recommended(platforms: list[str], project_facts: set[str]) -> list[Skill]:
    """Core skills of the project's platforms, and the detected ones that fit."""
    return [
        s
        for s in for_platforms(platforms)
        if s.tier == "core" or (s.tier == "detected" and set(s.when) <= project_facts)
    ]


def for_role(names: list[str], role: str) -> list[Skill]:
    """The catalog skills among `names` that help this role."""
    return [BY_NAME[n] for n in names if n in BY_NAME and role in BY_NAME[n].roles]
