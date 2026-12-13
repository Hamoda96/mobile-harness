"""Turn eval results (JSON lines) into tables: one row for each variant, one for each task."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core import metrics


def load(paths: list[Path]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for path in paths:
        files = sorted(path.glob("*.jsonl")) if path.is_dir() else [path]
        for file in files:
            items += [i for i in metrics.load(file) if "variant" in i]
    return items


def _k(tokens: float) -> str:
    return f"{tokens / 1000:.0f}k" if tokens >= 1000 else str(int(tokens))


def _rate(passed: int, judged: int) -> str:
    return f"{passed}/{judged} ({100 * passed // judged}%)" if judged else "-"


def by_variant(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    order: list[str] = []
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        if item["variant"] not in groups:
            order.append(item["variant"])
        groups.setdefault(item["variant"], []).append(item)
    rows = []
    for name in order:
        group = groups[name]
        judged = [i for i in group if i.get("passed") is not None]
        rows.append(
            {
                "variant": name,
                "runs": len(group),
                "passed": sum(1 for i in judged if i["passed"]),
                "judged": len(judged),
                "median_tokens": metrics._median([float(i.get("tokens", 0)) for i in group]),
                "median_minutes": metrics._median([float(i.get("wall_minutes", 0)) for i in group]),
                "qa_fails": sum(int(i.get("qa_fails", 0)) for i in group),
                "check_fails": sum(int(i.get("check_fails", 0)) for i in group),
                "blocked": sum(1 for i in group if i.get("outcome") == "blocked"),
            }
        )
    return rows


def markdown(items: list[dict[str, Any]]) -> str:
    if not items:
        return "No eval results yet. Run: mobile-harness eval run"
    lines = [
        "| Variant | Passed | Median tokens | Median minutes | QA fails | Check fails | Blocked |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in by_variant(items):
        lines.append(
            f"| {row['variant']} | {_rate(row['passed'], row['judged'])} | "
            f"{_k(row['median_tokens'])} | {row['median_minutes']} | {row['qa_fails']} | "
            f"{row['check_fails']} | {row['blocked']} |"
        )
    variants = [row["variant"] for row in by_variant(items)]
    lines += ["", "| Task | " + " | ".join(variants) + " |", "|---" * (len(variants) + 1) + "|"]
    tasks: list[str] = []
    for item in items:
        if item["task"] not in tasks:
            tasks.append(item["task"])
    for task in tasks:
        cells = []
        for variant in variants:
            runs = [i for i in items if i["task"] == task and i["variant"] == variant]
            judged = [i for i in runs if i.get("passed") is not None]
            if not runs:
                cells.append("")
                continue
            tokens = _k(metrics._median([float(i.get("tokens", 0)) for i in runs]))
            cells.append(f"{sum(1 for i in judged if i['passed'])}/{len(judged)}, {tokens}")
        lines.append(f"| {task} | " + " | ".join(cells) + " |")
    versions = sorted({str(i.get("harness")) for i in items})
    lines += ["", f"{len(items)} runs, mobile-harness {', '.join(versions)}."]
    return "\n".join(lines)
