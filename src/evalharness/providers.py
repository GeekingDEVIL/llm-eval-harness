"""Provider layer: one request/response shape, three implementations.

``AnthropicProvider`` calls the Messages API through the official SDK. ``ReplayProvider`` serves completions a
``RecordingProvider`` wrote earlier, so a recorded live run replays in CI with no key and no cost. The fake Messages
API for fully offline runs lives in :mod:`evalharness.fakes`.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

import anthropic


@dataclass(frozen=True)
class Request:
    model: str
    system: str
    messages: tuple[dict[str, str], ...]
    max_tokens: int = 4096
    effort: str = "medium"
    json_schema: dict[str, Any] | None = None
    metadata: dict[str, str] = field(default_factory=dict, compare=False, hash=False)

    def cache_key(self) -> str:
        """Stable key for record/replay: everything the model sees, nothing about who asked."""
        payload = {
            "model": self.model,
            "system": self.system,
            "messages": list(self.messages),
            "max_tokens": self.max_tokens,
            "effort": self.effort,
            "json_schema": self.json_schema,
        }
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def add(self, other: Usage) -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_tokens += other.cache_read_tokens
        self.cache_write_tokens += other.cache_write_tokens


@dataclass
class Completion:
    text: str
    stop_reason: str
    model: str
    usage: Usage
    latency_ms: int
    refusal_category: str | None = None
    refusal_explanation: str | None = None
    request_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Completion:
        usage = Usage(**data["usage"])
        return cls(**{**data, "usage": usage})


class ProviderError(Exception):
    """A failure the harness attributes to plumbing, never to the model: goes to errors.jsonl."""

    def __init__(self, failure_class: str, message: str) -> None:
        super().__init__(message)
        self.failure_class = failure_class


class Provider(Protocol):
    name: str

    def complete(self, request: Request) -> Completion: ...


class AnthropicProvider:
    """The real thing. Credentials come from the environment (ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN or an
    ``ant auth login`` profile); never from this code."""

    name = "anthropic"

    def __init__(self, timeout_s: float = 120.0, max_retries: int = 3) -> None:
        self._client = anthropic.Anthropic(timeout=timeout_s, max_retries=max_retries)

    def complete(self, request: Request) -> Completion:
        output_config: dict[str, Any] = {"effort": request.effort}
        if request.json_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": request.json_schema}
        # Plain dicts are what the harness stores and replays; the SDK accepts them at runtime.
        params: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "system": request.system,
            "messages": list(request.messages),
            "output_config": output_config,
        }
        started = time.perf_counter()
        try:
            response = self._client.messages.create(**params)
        except anthropic.RateLimitError as error:
            raise ProviderError("rate_limited", str(error)) from error
        except anthropic.APITimeoutError as error:
            raise ProviderError("timeout", str(error)) from error
        except anthropic.APIConnectionError as error:
            raise ProviderError("connection", str(error)) from error
        except anthropic.APIStatusError as error:
            failure_class = "server_error" if error.status_code >= 500 else "request_rejected"
            raise ProviderError(failure_class, f"{error.status_code}: {error.message}") from error
        latency_ms = int((time.perf_counter() - started) * 1000)
        text = "".join(block.text for block in response.content if block.type == "text")
        usage = Usage(
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            cache_read_tokens=response.usage.cache_read_input_tokens or 0,
            cache_write_tokens=response.usage.cache_creation_input_tokens or 0,
        )
        details = response.stop_details if response.stop_reason == "refusal" else None
        return Completion(
            text=text,
            stop_reason=str(response.stop_reason),
            model=response.model,
            usage=usage,
            latency_ms=latency_ms,
            refusal_category=getattr(details, "category", None),
            refusal_explanation=getattr(details, "explanation", None),
            request_id=response._request_id,
        )


class ReplayMissError(ProviderError):
    def __init__(self, key: str) -> None:
        super().__init__("replay_miss", f"no recorded completion for request {key[:12]}; record it first")


class ReplayProvider:
    """Serves recorded completions keyed by the request's cache key."""

    name = "replay"

    def __init__(self, path: Path) -> None:
        self.path = path
        self._store: dict[str, Completion] = {}
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    row = json.loads(line)
                    self._store[row["key"]] = Completion.from_dict(row["completion"])

    def __len__(self) -> int:
        return len(self._store)

    def complete(self, request: Request) -> Completion:
        key = request.cache_key()
        if key not in self._store:
            raise ReplayMissError(key)
        return self._store[key]


class RecordingProvider:
    """Wraps another provider and appends every completion to a JSONL file a ReplayProvider can read."""

    name = "recording"

    def __init__(self, inner: Provider, path: Path) -> None:
        self.inner = inner
        self.path = path
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)

    def complete(self, request: Request) -> Completion:
        completion = self.inner.complete(request)
        row = {"key": request.cache_key(), "model": request.model, "completion": completion.to_dict()}
        with self._lock, self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        return completion
