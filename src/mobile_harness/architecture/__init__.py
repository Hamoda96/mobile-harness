"""Architecture profiles and the scan that finds which one a project follows."""

from __future__ import annotations

from .detect import CLEAN, MIXED, NEW, OTHER, UNCLEAR, Report, analyze
from .profiles import (
    EXISTING,
    LABEL,
    PLATFORMS,
    Profile,
    all_profiles,
    chosen,
    for_platform,
    get,
    names,
    problems,
    recommended,
    rules_text,
)

__all__ = [
    "CLEAN",
    "EXISTING",
    "LABEL",
    "MIXED",
    "NEW",
    "OTHER",
    "PLATFORMS",
    "UNCLEAR",
    "Profile",
    "Report",
    "all_profiles",
    "analyze",
    "chosen",
    "for_platform",
    "get",
    "names",
    "problems",
    "recommended",
    "rules_text",
]
