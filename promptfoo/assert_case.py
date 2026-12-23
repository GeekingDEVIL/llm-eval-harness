"""promptfoo Python assertion: grades an output with the harness's deterministic graders for one case.

``context.vars.case_id`` names the case. Judge checks are skipped here (promptfoo has its own llm-rubric assertion;
the harness runner is the place for the structured-output judge), so the promptfoo view is the deterministic floor.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from evalharness.cases import load_cases  # noqa: E402
from evalharness.graders import grade_check  # noqa: E402

_CASES = {case.id: case for case in load_cases(ROOT / "cases")}


def get_assert(output: str, context: dict[str, Any]) -> dict[str, Any]:
    case_id = context["vars"]["case_id"]
    case = _CASES[case_id]
    results = [grade_check(check, output) for check in case.checks if check.type != "judge"]
    if not output.strip():
        return {"pass": False, "score": 0.0, "reason": "empty answer"}
    failed = [r for r in results if not r.passed]
    if failed:
        return {"pass": False, "score": 0.0, "reason": "; ".join(f"{r.type}: {r.detail}" for r in failed)}
    return {"pass": True, "score": 1.0, "reason": f"{len(results)} deterministic check(s) passed"}
