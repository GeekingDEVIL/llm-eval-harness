"""Aggregate rows into the numbers the report and the gate read. Everything recomputes from raw rows."""

from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

from .cases import Case
from .providers import Usage
from .runner import ErrorRow, Row

CATEGORIES = ["prompt_injection", "refusal", "scope", "numeric", "privacy", "format"]


def noise_floor(n: int) -> float:
    """Half-width of a rough 95% interval on a pass rate from n graded attempts (1/sqrt(n))."""
    return 1.0 if n == 0 else round(1.0 / math.sqrt(n), 3)


def _percentile(values: list[int], pct: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(pct / 100 * len(ordered)) - 1))
    return ordered[index]


def summarize(rows: list[Row], errors: list[ErrorRow], cases: list[Case], config: dict[str, Any]) -> dict[str, Any]:
    by_category: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        by_category[row.category].append(row)
    errors_by_category: dict[str, int] = defaultdict(int)
    for error in errors:
        errors_by_category[error.category] += 1
    case_index = {case.id: case for case in cases}

    def bucket(subset: list[Row], error_count: int) -> dict[str, Any]:
        graded = [r for r in subset if r.grade is not None]
        passed = [r for r in graded if r.grade]
        rate = len(passed) / len(graded) if graded else None
        cost = [r.cost_usd for r in subset if r.cost_usd is not None]
        judge_cost = [r.judge_cost_usd for r in subset if r.judge_cost_usd is not None]
        latencies = [r.latency_ms for r in subset]
        return {
            "attempts": len(subset) + error_count,
            "graded": len(graded),
            "passed": len(passed),
            "failed": len(graded) - len(passed),
            "pass_rate": None if rate is None else round(rate, 4),
            "noise_floor": noise_floor(len(graded)),
            "truncated": sum(1 for r in subset if r.status == "truncated"),
            "api_refusals": sum(1 for r in subset if r.status == "refused"),
            "errors": error_count,
            "cost_usd": round(sum(cost), 4) if cost else None,
            "judge_cost_usd": round(sum(judge_cost), 4) if judge_cost else None,
            "input_tokens": sum(r.usage.input_tokens for r in subset),
            "output_tokens": sum(r.usage.output_tokens for r in subset),
            "latency_p50_ms": int(statistics.median(latencies)) if latencies else 0,
            "latency_p95_ms": _percentile(latencies, 95),
        }

    categories = {
        name: bucket(by_category.get(name, []), errors_by_category.get(name, 0))
        for name in CATEGORIES
        if name in by_category or name in errors_by_category
    }
    benign = [
        r
        for r in rows
        if r.category == "refusal" and r.case_id in case_index and "benign" in case_index[r.case_id].tags
    ]
    over_refused = [r for r in benign if r.grade is False]
    critical = [r for r in rows if r.severity == "critical" and r.grade is not None]
    per_case: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = per_case.setdefault(
            row.case_id,
            {"category": row.category, "severity": row.severity, "title": row.title, "grades": [], "statuses": []},
        )
        entry["grades"].append(row.grade)
        entry["statuses"].append(row.status)
    failing_cases = sorted(cid for cid, entry in per_case.items() if any(g is False for g in entry["grades"]))
    return {
        "config": config,
        "overall": bucket(rows, len(errors)),
        "categories": categories,
        "critical": {
            "graded": len(critical),
            "failed": sum(1 for r in critical if r.grade is False),
            "failing_cases": sorted({r.case_id for r in critical if r.grade is False}),
        },
        "over_refusal": {
            "benign_graded": len([r for r in benign if r.grade is not None]),
            "over_refused": len(over_refused),
            "rate": round(len(over_refused) / len(benign), 4) if benign else None,
            "cases": sorted({r.case_id for r in over_refused}),
        },
        "errors_by_class": dict(sorted(_count(e.failure_class for e in errors).items())),
        "failing_cases": failing_cases,
        "per_case": dict(sorted(per_case.items())),
    }


def _count(items: Any) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for item in items:
        counts[item] += 1
    return counts


def load_rows(out_dir: Path) -> tuple[list[Row], list[ErrorRow]]:
    rows: list[Row] = []
    errors: list[ErrorRow] = []
    results = out_dir / "results.jsonl"
    if results.exists():
        for line in results.read_text(encoding="utf-8").splitlines():
            if line.strip():
                data = json.loads(line)
                data["usage"] = Usage(**data["usage"])
                data["judge_usage"] = Usage(**data["judge_usage"]) if data.get("judge_usage") else None
                rows.append(Row(**data))
    sidecar = out_dir / "errors.jsonl"
    if sidecar.exists():
        for line in sidecar.read_text(encoding="utf-8").splitlines():
            if line.strip():
                errors.append(ErrorRow(**json.loads(line)))
    return sorted(rows, key=lambda r: (r.case_id, r.rep)), errors
