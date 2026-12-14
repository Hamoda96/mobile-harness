"""Classify provider failures, so the right thing happens next.

Limits and outages move the role to the next allowed provider. Everything else stops
and is reported, because switching would only hide the real problem.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta, tzinfo
from enum import StrEnum
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class ErrorKind(StrEnum):
    USAGE_LIMIT = "usage_limit"  # plan quota used up (session, weekly, model limit)
    RATE_LIMIT = "rate_limit"  # too many requests right now
    OVERLOADED = "overloaded"  # the vendor is busy or down
    AUTH = "auth"  # not signed in, expired token, bad key
    BILLING = "billing"  # no credit
    MODEL_NOT_FOUND = "model_not_found"
    CONTEXT_TOO_LONG = "context_too_long"
    NOT_INSTALLED = "not_installed"
    TIMEOUT = "timeout"
    BAD_OUTPUT = "bad_output"  # the answer did not match the required JSON schema
    UNKNOWN = "unknown"


# Errors where another provider can do the job instead.
SWITCH_PROVIDER = frozenset(
    {
        ErrorKind.USAGE_LIMIT,
        ErrorKind.RATE_LIMIT,
        ErrorKind.OVERLOADED,
        ErrorKind.AUTH,
        ErrorKind.BILLING,
        ErrorKind.MODEL_NOT_FOUND,
        ErrorKind.NOT_INSTALLED,
    }
)

# Errors that actually represent a quota or rate limit (as opposed to auth or model config).
LIMIT_ERRORS = frozenset({ErrorKind.USAGE_LIMIT, ErrorKind.RATE_LIMIT})

# How long to leave a provider alone when the message gives no reset time.
DEFAULT_COOLDOWN = {
    ErrorKind.USAGE_LIMIT: timedelta(minutes=60),
    ErrorKind.RATE_LIMIT: timedelta(minutes=2),
    ErrorKind.OVERLOADED: timedelta(minutes=5),
    ErrorKind.AUTH: timedelta(hours=1),
    ErrorKind.BILLING: timedelta(hours=12),
    ErrorKind.MODEL_NOT_FOUND: timedelta(minutes=10),
    ErrorKind.NOT_INSTALLED: timedelta(hours=12),
}

_RULES: list[tuple[ErrorKind, re.Pattern[str]]] = [
    (
        ErrorKind.USAGE_LIMIT,
        re.compile(
            r"hit your (?:session |weekly |opus |usage |\w+ )?limit|usage limit|"
            r"limit reached|quota (?:exceeded|exhausted)|resource_exhausted|"
            r"out of (?:usage|quota)|credits? (?:have been )?(?:used|exhausted)",
            re.IGNORECASE,
        ),
    ),
    (
        ErrorKind.BILLING,
        re.compile(r"credit balance is too low|billing_error|payment required|\b402\b", re.I),
    ),
    (
        ErrorKind.AUTH,
        re.compile(
            r"not logged in|please run /login|run `?codex login|authentication[_ ](?:error|failed)|"
            r"invalid api key|oauth token (?:has )?expired|unauthori[sz]ed|\b401\b|"
            r"not signed in|login required",
            re.IGNORECASE,
        ),
    ),
    (
        ErrorKind.MODEL_NOT_FOUND,
        re.compile(
            r"model_not_found|model .{0,60}(?:not found|does not exist|not supported|"
            r"not available)|issue with the selected model|unknown model",
            re.IGNORECASE,
        ),
    ),
    (
        ErrorKind.CONTEXT_TOO_LONG,
        re.compile(r"prompt is too long|context[_ ]length|context window|too many tokens", re.I),
    ),
    (
        ErrorKind.RATE_LIMIT,
        re.compile(r"rate[_ ]limit|too many requests|\b429\b", re.IGNORECASE),
    ),
    (
        ErrorKind.OVERLOADED,
        re.compile(
            r"overloaded|\b529\b|\b503\b|service unavailable|server_error|internal server error|"
            r"stream disconnected|temporarily unavailable",
            re.IGNORECASE,
        ),
    ),
]


def classify(text: str) -> ErrorKind:
    for kind, pattern in _RULES:
        if pattern.search(text or ""):
            return kind
    return ErrorKind.UNKNOWN


_DURATION = re.compile(
    r"(?:try again|retry|resets?|available again)\s+in\s+"
    r"(?P<body>(?:\d+\s*(?:days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b[\s,and]*)+)",
    re.IGNORECASE,
)
_PART = re.compile(r"(\d+)\s*(days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b", re.I)
_CLOCK = re.compile(
    r"(?:resets?|try again|available again)\s+(?:at\s+)?"
    r"(?:(?P<month>[A-Z][a-z]{2,8})\s+(?P<day>\d{1,2}),?\s+(?:at\s+)?)?"
    r"(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<ampm>[ap]\.?m\.?)?"
    r"(?:\s*\((?P<tz>[A-Za-z_]+/[A-Za-z_/]+|UTC)\))?",
    re.IGNORECASE,
)
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})")
_MONTHS = {
    name: index
    for index, name in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"],
        start=1,
    )
}


def parse_retry_at(text: str, now: datetime | None = None) -> datetime | None:
    """Find when a limit resets, from messages like "resets 3pm (Africa/Cairo)",
    "try again in 2 days 3 hours" or an ISO timestamp. Returns an aware UTC time."""
    now = now or datetime.now(UTC)
    text = text or ""
    match = _DURATION.search(text)
    if match:
        seconds = 0
        for amount, unit in _PART.findall(match.group("body")):
            unit = unit.lower()
            factor = 86400 if unit.startswith("d") else 3600 if unit.startswith("h") else 1
            if unit.startswith("m"):
                factor = 60
            seconds += int(amount) * factor
        if seconds:
            return now + timedelta(seconds=seconds)
    match = _ISO.search(text)
    if match:
        try:
            stamp = datetime.fromisoformat(match.group(0).replace("Z", "+00:00"))
            return stamp.astimezone(UTC)
        except ValueError:
            pass
    match = _CLOCK.search(text)
    if match and (match.group("ampm") or match.group("minute")):
        return _clock_time(match, now)
    return None


def _clock_time(match: re.Match[str], now: datetime) -> datetime | None:
    hour = int(match.group("hour"))
    minute = int(match.group("minute") or 0)
    ampm = (match.group("ampm") or "").lower().replace(".", "")
    if ampm == "pm" and hour < 12:
        hour += 12
    if ampm == "am" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return None
    zone: tzinfo = UTC
    if match.group("tz"):
        try:
            zone = ZoneInfo(match.group("tz"))
        except (ZoneInfoNotFoundError, ValueError):
            # Windows has no time zone database without the tzdata package. The CLIs
            # print reset times in the user's own zone, so the local zone is the best guess.
            zone = now.astimezone().tzinfo or UTC
    local_now = now.astimezone(zone)
    candidate = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    month = match.group("month")
    if month and month[:3].lower() in _MONTHS:
        try:
            candidate = candidate.replace(
                month=_MONTHS[month[:3].lower()], day=int(match.group("day"))
            )
        except ValueError:
            return None
        if candidate < local_now:
            candidate = candidate.replace(year=candidate.year + 1)
    elif candidate <= local_now:
        candidate += timedelta(days=1)
    return candidate.astimezone(UTC)
