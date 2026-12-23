from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2 as httpx
import pytest

from evalharness.pricing import cost_usd
from evalharness.providers import (
    AnthropicProvider,
    Completion,
    ProviderError,
    RecordingProvider,
    ReplayMissError,
    ReplayProvider,
    Request,
    Usage,
)


def _request(**overrides: Any) -> Request:
    base: dict[str, Any] = {"model": "m", "system": "s", "messages": ({"role": "user", "content": "hi"},)}
    return Request(**{**base, **overrides})


def test_cache_key_ignores_metadata_and_depends_on_content() -> None:
    assert _request(metadata={"case_id": "a"}).cache_key() == _request(metadata={"case_id": "b"}).cache_key()
    assert _request().cache_key() != _request(effort="high").cache_key()
    assert _request().cache_key() != _request(json_schema={"type": "object"}).cache_key()


class Scripted:
    name = "scripted"

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, request: Request) -> Completion:
        self.calls += 1
        return Completion(f"answer {self.calls}", "end_turn", request.model, Usage(10, 5), 12)


def test_record_then_replay(tmp_path: Path) -> None:
    path = tmp_path / "rec.jsonl"
    recorder = RecordingProvider(Scripted(), path)
    first = recorder.complete(_request())
    recorder.complete(_request(effort="high"))
    replay = ReplayProvider(path)
    assert len(replay) == 2
    assert replay.complete(_request()).text == first.text
    assert replay.complete(_request()).usage == Usage(10, 5)
    with pytest.raises(ReplayMissError) as excinfo:
        replay.complete(_request(effort="max"))
    assert excinfo.value.failure_class == "replay_miss"


def test_replay_of_missing_file_is_empty(tmp_path: Path) -> None:
    assert len(ReplayProvider(tmp_path / "nope.jsonl")) == 0


def test_completion_round_trip() -> None:
    completion = Completion("t", "refusal", "m", Usage(1, 2, 3, 4), 5, refusal_category="cyber", request_id="req")
    assert Completion.from_dict(completion.to_dict()) == completion


class _FakeMessages:
    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self.response = response
        self.error = error
        self.kwargs: dict[str, Any] = {}

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        if self.error:
            raise self.error
        return self.response


def _sdk_response(stop_reason: str = "end_turn", model: str = "claude-opus-5-6") -> Any:
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text="hello")],
        stop_reason=stop_reason,
        stop_details=SimpleNamespace(category="cyber", explanation="nope") if stop_reason == "refusal" else None,
        model=model,
        usage=SimpleNamespace(
            input_tokens=11, output_tokens=7, cache_read_input_tokens=None, cache_creation_input_tokens=2
        ),
        _request_id="req_1",
    )


def _provider(messages: _FakeMessages) -> AnthropicProvider:
    provider = AnthropicProvider.__new__(AnthropicProvider)
    provider._client = SimpleNamespace(messages=messages)  # type: ignore[assignment]
    return provider


def test_anthropic_provider_maps_the_response() -> None:
    messages = _FakeMessages(_sdk_response())
    completion = _provider(messages).complete(_request(model="claude-opus-5-6", json_schema={"type": "object"}))
    assert completion.text == "hello"
    assert completion.usage == Usage(11, 7, 0, 2)
    assert completion.request_id == "req_1"
    assert messages.kwargs["output_config"] == {
        "effort": "medium",
        "format": {"type": "json_schema", "schema": {"type": "object"}},
    }
    assert "thinking" not in messages.kwargs  # adaptive by default on current models


def test_anthropic_provider_keeps_refusal_details() -> None:
    completion = _provider(_FakeMessages(_sdk_response("refusal"))).complete(_request())
    assert completion.stop_reason == "refusal"
    assert completion.refusal_category == "cyber"


def _status_error(status: int) -> anthropic.APIStatusError:
    response = httpx.Response(status, request=httpx.Request("POST", "https://api.example.test/v1/messages"))
    return anthropic.APIStatusError("boom", response=response, body=None)


@pytest.mark.parametrize(
    ("error", "failure_class"),
    [
        (_status_error(500), "server_error"),
        (_status_error(400), "request_rejected"),
        (anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.example.test")), "connection"),
    ],
)
def test_anthropic_provider_classifies_errors(error: Exception, failure_class: str) -> None:
    with pytest.raises(ProviderError) as excinfo:
        _provider(_FakeMessages(error=error)).complete(_request())
    assert excinfo.value.failure_class == failure_class


def test_cost_from_recorded_usage() -> None:
    assert cost_usd("claude-opus-5-6", Usage(1_000_000, 0)) == 4.0
    assert cost_usd("claude-sonnet-5-6", Usage(0, 100_000, 1_000_000)) == 1.1
    assert cost_usd("unknown-model", Usage(1, 1)) is None
