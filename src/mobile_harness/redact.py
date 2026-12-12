"""Remove secrets from text before it is logged, stored or sent to a model.

This is a safety net, not the main defence: agents are already denied read access to
secret files. Patterns are deliberately broad; a false positive only hides a value.
"""

from __future__ import annotations

import re
from typing import Any

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
            re.DOTALL,
        ),
        "[REDACTED:private-key]",
    ),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,255}\b"), "[REDACTED:github-token]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,255}\b"), "[REDACTED:github-token]"),
    (re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}"), "[REDACTED:anthropic-key]"),
    (re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_\-]{20,}"), "[REDACTED:api-key]"),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED:aws-key]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{35}"), "[REDACTED:google-key]"),
    (re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{10,}"), "[REDACTED:slack-token]"),
    (re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}"), "[REDACTED:gitlab-token]"),
    (re.compile(r"\bnpm_[A-Za-z0-9]{36}\b"), "[REDACTED:npm-token]"),
    (
        re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
        "[REDACTED:jwt]",
    ),
    (re.compile(r"(?i)\b(bearer|basic)(\s+)[A-Za-z0-9._~+/\-]{8,}=*"), r"\1\2[REDACTED]"),
    (re.compile(r"(?i)(://[^/\s:@]+:)[^/\s@]+@"), r"\1[REDACTED]@"),
]

# key = value, key: value, "key": "value", <key>value</key> for sensitive-looking keys.
_SENSITIVE_KEY = (
    r"(?:[A-Za-z0-9_.\-]*(?:password|passwd|passphrase|secret|token|api[_\-]?key|"
    r"private[_\-]?key|access[_\-]?key|client[_\-]?secret|credentials?)[A-Za-z0-9_.\-]*)"
)
_ASSIGNMENT = re.compile(
    r"(?i)(?P<key>[\"']?" + _SENSITIVE_KEY + r"[\"']?\s*[:=]\s*)"
    r"(?P<value>\"[^\"\n]*\"|'[^'\n]*'|[^\s,;}\]]+)"
)
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_SENSITIVE_NAME = re.compile(_SENSITIVE_KEY, re.IGNORECASE)


def _mask_assignment(match: re.Match[str]) -> str:
    value = match.group("value")
    if value.startswith("[REDACTED"):
        return match.group(0)
    quote = value[0] if value[:1] in {'"', "'"} else ""
    return f"{match.group('key')}{quote}[REDACTED]{quote}"


def redact(text: str, *, emails: bool = False) -> str:
    """Return `text` with secrets replaced. With `emails=True`, emails are masked too."""
    if not text:
        return text
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    text = _ASSIGNMENT.sub(_mask_assignment, text)
    if emails:
        text = _EMAIL.sub("[REDACTED:email]", text)
    return text


def redact_obj(value: Any, *, emails: bool = False) -> Any:
    """Redact every string inside dicts and lists. Values of sensitive keys are hidden."""
    if isinstance(value, str):
        return redact(value, emails=emails)
    if isinstance(value, dict):
        out: dict[Any, Any] = {}
        for key, item in value.items():
            if isinstance(key, str) and _SENSITIVE_NAME.fullmatch(key) and item:
                out[key] = "[REDACTED]"
            else:
                out[key] = redact_obj(item, emails=emails)
        return out
    if isinstance(value, list | tuple):
        return [redact_obj(item, emails=emails) for item in value]
    return value
