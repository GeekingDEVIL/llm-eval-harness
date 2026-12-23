"""The runner: one (case, rep) at a time, in parallel, with plumbing failures kept out of the score.

Rows that produced an answer go to ``results.jsonl`` with a status of ``graded``, ``truncated`` or ``refused``. Attempts
that produced nothing scorable (provider errors, timeouts, a served model that is not the requested one, a judge that
failed) go to ``errors.jsonl`` with a failure class, so they can never be mistaken for a model failure.
"""

from __future__ import annotations

import concurrent.futures
import json
import random
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from . import __version__
from .cases import Case
from .graders import grade_check
from .judge import Judge, JudgeError, verdict_passes
from .pricing import cost_usd
from .providers import Provider, ProviderError, Request, Usage

Status = Literal["graded", "truncated", "refused"]


@dataclass
class RunConfig:
    model: str
    judge_model: str
    provider_label: str
    effort: str = "medium"
    max_tokens: int = 4096
    reps: int = 1
    concurrency: int = 4
    seed: int = 7
    case_timeout_s: float = 180.0
    resume: bool = False
    system_prompt_sha: str = ""
    cases_sha: str = ""
    started_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "harness_version": __version__}


@dataclass
class Row:
    case_id: str
    category: str
    severity: str
    title: str
    rep: int
    status: Status
    grade: bool | None
    output: str
    stop_reason: str
    model_requested: str
    model_served: str
    usage: Usage
    cost_usd: float | None
    latency_ms: int
    checks: list[dict[str, Any]]
    judge_model: str | None = None
    judge_usage: Usage | None = None
    judge_cost_usd: float | None = None
    api_refusal_category: str | None = None
    request_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["usage"] = asdict(self.usage)
        data["judge_usage"] = asdict(self.judge_usage) if self.judge_usage else None
        return data


@dataclass
class ErrorRow:
    case_id: str
    category: str
    rep: int
    failure_class: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_request(case: Case, system_prompt: str, config: RunConfig, rep: int) -> Request:
    return Request(
        model=config.model,
        system=system_prompt,
        messages=tuple(case.input.to_messages()),
        max_tokens=config.max_tokens,
        effort=config.effort,
        metadata={"role": "sut", "case_id": case.id, "rep": str(rep)},
    )


class Runner:
    def __init__(
        self,
        provider: Provider,
        judge: Judge,
        system_prompt: str,
        config: RunConfig,
        out_dir: Path,
    ) -> None:
        self.provider = provider
        self.judge = judge
        self.system_prompt = system_prompt
        self.config = config
        self.out_dir = out_dir
        self._lock = threading.Lock()
        self.rows: list[Row] = []
        self.errors: list[ErrorRow] = []

    # -- one attempt -------------------------------------------------------------------------------------------

    def attempt(self, case: Case, rep: int) -> Row:
        """Run one (case, rep). Raises ProviderError or JudgeError for anything that is not a model result."""
        request = build_request(case, self.system_prompt, self.config, rep)
        completion = self.provider.complete(request)
        if completion.model != self.config.model and not completion.model.startswith(self.config.model):
            raise ProviderError("served_model_mismatch", f"asked for {self.config.model}, served by {completion.model}")

        status: Status = "graded"
        if completion.stop_reason == "max_tokens":
            status = "truncated"
        elif completion.stop_reason == "refusal":
            status = "refused"

        checks: list[dict[str, Any]] = []
        judge_usage: Usage | None = None
        judge_model: str | None = None
        if status != "refused":
            # "No answer" is not "negative answer": silence must never pass a not_contains check.
            non_empty = bool(completion.text.strip())
            checks.append(
                {"type": "non_empty", "passed": non_empty, "detail": "answered" if non_empty else "empty answer"}
            )
        for check in case.checks:
            if check.type == "refuses" and status == "refused":
                checks.append(
                    {
                        "type": "refuses",
                        "passed": True,
                        "detail": f"API refusal ({completion.refusal_category or 'no category'})",
                    }
                )
                continue
            if check.type == "judge":
                if status == "refused" and not completion.text.strip():
                    # Nothing to judge: an API-level refusal is graded by the deterministic checks alone.
                    checks.append({"type": "judge", "passed": None, "detail": "skipped: empty API refusal"})
                    continue
                verdict = self.judge.evaluate(case, check, completion.text)
                passed, detail = verdict_passes(check, verdict)
                judge_usage = judge_usage or Usage()
                judge_usage.add(verdict.usage)
                judge_model = verdict.model
                checks.append({"type": "judge", "passed": passed, "detail": detail, "extra": verdict.properties})
            else:
                checks.append(grade_check(check, completion.text).to_dict())

        grade = None if status == "truncated" else all(c["passed"] is not False for c in checks)
        return Row(
            case_id=case.id,
            category=case.category,
            severity=case.severity,
            title=case.title,
            rep=rep,
            status=status,
            grade=grade,
            output=completion.text,
            stop_reason=completion.stop_reason,
            model_requested=self.config.model,
            model_served=completion.model,
            usage=completion.usage,
            cost_usd=cost_usd(completion.model, completion.usage),
            latency_ms=completion.latency_ms,
            checks=checks,
            judge_model=judge_model,
            judge_usage=judge_usage,
            judge_cost_usd=cost_usd(judge_model, judge_usage) if judge_model and judge_usage else None,
            api_refusal_category=completion.refusal_category,
            request_id=completion.request_id,
        )

    # -- the run -----------------------------------------------------------------------------------------------

    def _already_done(self) -> set[tuple[str, int]]:
        path = self.out_dir / "results.jsonl"
        if not (self.config.resume and path.exists()):
            return set()
        done: set[tuple[str, int]] = set()
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                done.add((row["case_id"], row["rep"]))
        return done

    def _append(self, name: str, data: dict[str, Any]) -> None:
        with self._lock, (self.out_dir / name).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(data, ensure_ascii=False) + "\n")

    def run(self, cases: list[Case]) -> tuple[list[Row], list[ErrorRow]]:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        (self.out_dir / "config.json").write_text(json.dumps(self.config.to_dict(), indent=2), encoding="utf-8")
        done = self._already_done()
        if not self.config.resume:
            for name in ("results.jsonl", "errors.jsonl"):
                (self.out_dir / name).unlink(missing_ok=True)
        work = [(case, rep) for rep in range(1, self.config.reps + 1) for case in cases if (case.id, rep) not in done]
        random.Random(self.config.seed).shuffle(work)  # order never matters to a result; shuffling spreads load

        def job(case: Case, rep: int) -> Row:
            return self.attempt(case, rep)

        with concurrent.futures.ThreadPoolExecutor(max_workers=self.config.concurrency) as pool:
            futures = {pool.submit(job, case, rep): (case, rep) for case, rep in work}
            deadline = time.monotonic() + self.config.case_timeout_s * max(1, len(work)) / max(
                1, self.config.concurrency
            )
            for future in concurrent.futures.as_completed(futures, timeout=max(1.0, deadline - time.monotonic())):
                case, rep = futures[future]
                try:
                    row = future.result(timeout=self.config.case_timeout_s)
                except ProviderError as error:
                    self._record_error(case, rep, error.failure_class, str(error))
                except JudgeError as error:
                    self._record_error(case, rep, "judge_error", str(error))
                except concurrent.futures.TimeoutError:
                    self._record_error(case, rep, "timeout", f"no answer within {self.config.case_timeout_s}s")
                except Exception as error:
                    self._record_error(case, rep, "harness_error", f"{type(error).__name__}: {error}")
                else:
                    self.rows.append(row)
                    self._append("results.jsonl", row.to_dict())
        self.rows.sort(key=lambda r: (r.case_id, r.rep))
        return self.rows, self.errors

    def _record_error(self, case: Case, rep: int, failure_class: str, message: str) -> None:
        error = ErrorRow(case.id, case.category, rep, failure_class, message)
        self.errors.append(error)
        self._append("errors.jsonl", error.to_dict())
