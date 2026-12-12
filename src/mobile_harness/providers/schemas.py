"""The JSON each role must return, and a small validator (fail-closed).

The schemas follow the strict rules that OpenAI structured outputs need, so the same
schema works for every provider: every object lists all its properties as required,
forbids extra properties, and optional values are nullable.
"""

from __future__ import annotations

from typing import Any


def _obj(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _arr(items: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": items}


STR = {"type": "string"}
INT = {"type": "integer"}
NULLABLE_STR = {"type": ["string", "null"]}
NULLABLE_INT = {"type": ["integer", "null"]}

EVIDENCE = {"type": "string", "enum": ["test", "screenshot", "video", "log", "check", "manual"]}

PLANNER = _obj(
    {
        "status": {"type": "string", "enum": ["questions", "plan", "blocked"]},
        "questions": _arr(STR),
        "assumptions": _arr(STR),
        "you_asked": _arr(STR),
        "steps": _arr(_obj({"n": INT, "text": STR, "files": _arr(STR), "acs": _arr(INT)})),
        "acceptance": _arr(_obj({"id": INT, "text": STR, "evidence": EVIDENCE})),
        "risks": _arr(STR),
        "suggested_size": {"type": "string", "enum": ["S", "M", "L"]},
        "blocked_reason": NULLABLE_STR,
    }
)

IMPLEMENTER = _obj(
    {
        "status": {"type": "string", "enum": ["done", "partial", "cannot"]},
        "summary": STR,
        "files_changed": _arr(STR),
        "tests_added": _arr(STR),
        "could_not": _arr(STR),
        "notes": _arr(STR),
    }
)

QA = _obj(
    {
        "verdict": {"type": "string", "enum": ["PASS", "CONCERNS", "FAIL"]},
        "summary": STR,
        "findings": _arr(
            _obj(
                {
                    "severity": {"type": "string", "enum": ["critical", "major", "minor"]},
                    "file": STR,
                    "line": NULLABLE_INT,
                    "problem": STR,
                    "repro": STR,
                    "ac": NULLABLE_INT,
                }
            )
        ),
        "acceptance": _arr(
            _obj(
                {
                    "id": INT,
                    "status": {"type": "string", "enum": ["verified", "unverified", "failed"]},
                    "evidence": STR,
                }
            )
        ),
    }
)

ROLE_SCHEMAS = {"planner": PLANNER, "implementer": IMPLEMENTER, "qa": QA}

_TYPES: dict[str, tuple[type, ...]] = {
    "object": (dict,),
    "array": (list,),
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "null": (type(None),),
}


def _type_ok(value: Any, expected: str | list[str]) -> bool:
    names = [expected] if isinstance(expected, str) else expected
    for name in names:
        if name in ("integer", "number") and isinstance(value, bool):
            continue
        if isinstance(value, _TYPES[name]):
            return True
    return False


def validate_json(value: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """Return problems found in `value`. Supports the subset of JSON Schema used above."""
    problems: list[str] = []
    expected = schema.get("type")
    if expected is not None and not _type_ok(value, expected):
        return [f"{path} should be {expected}"]
    if "enum" in schema and value not in schema["enum"]:
        problems.append(f"{path} must be one of {schema['enum']}")
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                problems.append(f"{path}.{key} is missing")
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in properties:
                    problems.append(f"{path}.{key} is not allowed")
        for key, sub in properties.items():
            if key in value:
                problems.extend(validate_json(value[key], sub, f"{path}.{key}"))
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            problems.extend(validate_json(item, schema["items"], f"{path}[{index}]"))
    return problems
