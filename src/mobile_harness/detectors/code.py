"""Code-level checks: secrets in code, hardcoded user-facing text and colours, and
layouts that break in right-to-left languages such as Arabic."""

from __future__ import annotations

import re

from ..guard.globs import matches
from ..redact import looks_like_secret
from .base import DiffContext, Finding, Severity
from .tampering import is_test

THEME_FILES = (
    "**/theme/**",
    "**/Theme*.kt",
    "**/Color*.kt",
    "**/colors.xml",
    "**/*Theme*.swift",
    "**/*theme*.dart",
    "**/*colors*.dart",
    "**/*Colors*.swift",
    "**/tokens/**",
)
COMPOSE_TEXT = re.compile(r"\bText\(\s*(?:text\s*=\s*)?\"([^\"$]{3,})\"")
XML_TEXT = re.compile(r"android:(?:text|hint|contentDescription)=\"(?!@)([^\"]{3,})\"")
SWIFTUI_TEXT = re.compile(r"\b(?:Text|Button|Label)\(\s*\"([^\"\\]{3,})\"")
FLUTTER_TEXT = re.compile(r"\bText\(\s*'([^'$]{3,})'|\bText\(\s*\"([^\"$]{3,})\"")
RN_TEXT = re.compile(r"<Text[^>]*>\s*([A-Za-z][^<{]{2,})</Text>")
HARD_COLOR = re.compile(
    r"\bColor\(\s*0x[0-9A-Fa-f]{6,8}\s*\)|Color\.parseColor\(|#[0-9A-Fa-f]{6}\b|"
    r"\bColor\(\s*red:|UIColor\(\s*red:|Colors\.\w+\[\d+\]|Color\(0x[0-9A-Fa-f]{8}\)"
)
RTL = re.compile(
    r"\b(?:padding|margin|layout_margin|layout_padding)Left\b|paddingRight|marginRight|"
    r"layout_marginRight|gravity=\"(?:left|right)\"|TextAlign\.(?:Left|Right)\b|"
    r"Alignment\.(?:CenterStart|TopLeft|BottomLeft)\b|\.padding\(\s*(?:left|right)\s*=|"
    r"EdgeInsets\.only\(\s*(?:left|right):|EdgeInsets\.fromLTRB|Alignment\.(?:centerLeft|centerRight)|"
    r"\b(?:marginLeft|marginRight|paddingLeft|paddingRight|left|right):\s*\d"
)
UI_SUFFIXES = (".kt", ".java", ".xml", ".swift", ".dart", ".tsx", ".jsx", ".js", ".ts")


def detect(ctx: DiffContext) -> list[Finding]:
    findings: list[Finding] = []
    for change in ctx.changes:
        if change.status == "D" or change.binary:
            continue
        for number, text in change.added:
            if looks_like_secret(text):
                findings.append(
                    Finding(
                        "secrets",
                        Severity.CRITICAL,
                        change.path,
                        "This line looks like it contains a secret (key, token or password).",
                        line=number,
                        hint="Move it to local config or the CI secret store.",
                    )
                )
        if change.suffix not in UI_SUFFIXES or is_test(change.path):
            continue
        theme_file = matches(change.path, THEME_FILES) is not None
        for number, text in change.added:
            stripped = text.strip()
            if stripped.startswith(("//", "*", "#", "<!--", "import ", "Log.", "print(")):
                continue
            if any(
                p.search(text)
                for p in (COMPOSE_TEXT, XML_TEXT, SWIFTUI_TEXT, FLUTTER_TEXT, RN_TEXT)
            ):
                findings.append(
                    Finding(
                        "i18n",
                        Severity.WARNING,
                        change.path,
                        "Hardcoded user-facing text. Use string resources so it can be translated.",
                        line=number,
                    )
                )
            if not theme_file and HARD_COLOR.search(text):
                findings.append(
                    Finding(
                        "design-system",
                        Severity.WARNING,
                        change.path,
                        "Hardcoded colour. Use the design system's colours.",
                        line=number,
                    )
                )
            if RTL.search(text):
                findings.append(
                    Finding(
                        "rtl",
                        Severity.WARNING,
                        change.path,
                        "Left/right layout: use start/end so Arabic and other RTL "
                        "languages lay out correctly.",
                        line=number,
                    )
                )
    return findings
