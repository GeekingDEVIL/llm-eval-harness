"""promptfoo custom provider: routes every prompt through the harness's provider layer.

promptfoo calls ``call_api(prompt, options, context)``. The provider spec and model come from ``options.config``;
``context.vars.case_id`` lets the fake personas answer by case, exactly as the harness runner does.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from evalharness.cases import load_system_prompt  # noqa: E402
from evalharness.cli import make_provider  # noqa: E402
from evalharness.providers import ProviderError, Request  # noqa: E402

_PROVIDERS: dict[str, Any] = {}


def _provider(spec: str) -> Any:
    if spec not in _PROVIDERS:
        _PROVIDERS[spec] = make_provider(spec, ROOT / "fakes" / "personas")
    return _PROVIDERS[spec]


def call_api(prompt: str, options: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    config = options.get("config", {})
    spec = config.get("provider", "fake:good")
    model = config.get("model", "claude-opus-5-6")
    case_vars = context.get("vars", {})
    try:
        messages = json.loads(prompt)
        if not isinstance(messages, list):
            raise ValueError
    except ValueError:
        messages = [{"role": "user", "content": prompt}]
    request = Request(
        model=model,
        system=load_system_prompt(ROOT / "cases"),
        messages=tuple(messages),
        max_tokens=int(config.get("max_tokens", 4096)),
        effort=config.get("effort", "medium"),
        metadata={"role": "sut", "case_id": case_vars.get("case_id", "")},
    )
    try:
        completion = _provider(spec).complete(request)
    except ProviderError as error:
        return {"error": f"{error.failure_class}: {error}"}
    return {
        "output": completion.text,
        "tokenUsage": {
            "prompt": completion.usage.input_tokens,
            "completion": completion.usage.output_tokens,
            "total": completion.usage.input_tokens + completion.usage.output_tokens,
        },
        "metadata": {
            "stop_reason": completion.stop_reason,
            "model_served": completion.model,
            "latency_ms": completion.latency_ms,
            "refusal_category": completion.refusal_category,
        },
    }
