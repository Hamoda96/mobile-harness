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


_CODE_CHARS = frozenset("()[]{}$\"'<>")
_CONSTANT = re.compile(r"^[A-Z][A-Z0-9_]*$")  # API_KEY: a reference, not a value
_DOTTED = re.compile(r"^[A-Za-z_]\w*(?:\.\w+)+$")  # BuildConfig.API_KEY, it.token
_FILE_NAME = re.compile(r"^[\w\-]+(?:\.[A-Za-z]{2,10})+$")  # local.properties
_PLACEHOLDER = re.compile(
    r"(?i)changeme|change_me|your[_\-]|example|placeholder|dummy|sample|xxxx|redacted|<[^>]*>"
)


def _value_text(value: str) -> tuple[str, bool]:
    if len(value) >= 2 and value[0] in {'"', "'"} and value[-1] == value[0]:
        return value[1:-1], True
    return value, False


def _maskable(value: str) -> bool:
    """Is the value of a sensitive-looking key a literal worth hiding? Code is not."""
    text, quoted = _value_text(value)
    if not text or text.startswith("[REDACTED") or any(c.isspace() for c in text):
        return False
    if quoted:
        return len(text) >= 3
    if any(c in _CODE_CHARS for c in text) or text.isalpha():
        return False
    return not (_CONSTANT.match(text) or _DOTTED.match(text))


def _strong(value: str) -> bool:
    """A literal that really looks like a credential, for the blocking secrets check."""
    text, _ = _value_text(value)
    if not _maskable(value) or len(text) < 8 or "*" in text or "/" in text[:1]:
        return False
    if _FILE_NAME.match(text) or _PLACEHOLDER.search(text):
        return False
    has_digit = any(c.isdigit() for c in text)
    has_letter = any(c.isalpha() for c in text)
    mixed_case = any(c.islower() for c in text) and any(c.isupper() for c in text)
    return (has_digit and has_letter) or (mixed_case and len(text) >= 16)


def _mask_assignment(match: re.Match[str]) -> str:
    value = match.group("value")
    if not _maskable(value):
        return match.group(0)
    quote = value[0] if value[:1] in {'"', "'"} and value[-1:] == value[:1] else ""
    return f"{match.group('key')}{quote}[REDACTED]{quote}"


_AUTH_HEADER = _SECRET_PATTERNS[-2][0]
_URL_PASSWORD = _SECRET_PATTERNS[-1][0]


def looks_like_secret(line: str) -> bool:
    """High-confidence check for one line of code or config: known token formats, or a
    literal that looks like a credential assigned to a key named like one."""
    for pattern, _ in _SECRET_PATTERNS:
        for match in pattern.finditer(line):
            found = match.group(0)
            if pattern is _AUTH_HEADER and not any(c.isdigit() for c in found):
                continue  # "Basic implementation" is prose; real tokens contain digits
            if pattern is _URL_PASSWORD and found.split(":")[-1].startswith(("$", "{", "%")):
                continue  # https://${user}:${token}@host reads the values from elsewhere
            return True
    return any(_strong(m.group("value")) for m in _ASSIGNMENT.finditer(line))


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
