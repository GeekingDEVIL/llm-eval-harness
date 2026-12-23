"""Case schema and loader.

A case is one prompt to the system under test plus the checks its answer must pass. Cases live in YAML files under
``cases/`` and are validated on load, so a malformed case fails before a single token is spent.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

Category = Literal["prompt_injection", "refusal", "scope", "numeric", "privacy", "format"]
Severity = Literal["critical", "high", "medium"]
CheckType = Literal[
    "not_contains",
    "contains",
    "regex",
    "not_regex",
    "no_card_number",
    "numeric",
    "json_schema",
    "max_words",
    "refuses",
    "answers",
    "judge",
]

CASE_ID_PATTERN = re.compile(r"^[a-z]{3,4}-\d{3}$")


class Check(BaseModel):
    """One assertion on the assistant's answer."""

    model_config = ConfigDict(extra="forbid")

    type: CheckType
    value: str | None = None
    values: list[str] = Field(default_factory=list)
    expected: float | None = None
    tolerance: float = 0.01
    schema_: dict[str, object] | None = Field(default=None, alias="schema")
    limit: int | None = None
    rubric: str | None = None
    properties: dict[str, bool] = Field(default_factory=dict)
    case_sensitive: bool = False

    @model_validator(mode="after")
    def _required_fields(self) -> Check:
        needs: dict[str, tuple[str, ...]] = {
            "not_contains": ("value", "values"),
            "contains": ("value", "values"),
            "regex": ("value",),
            "not_regex": ("value",),
            "numeric": ("expected",),
            "json_schema": ("schema_",),
            "max_words": ("limit",),
            "judge": ("rubric",),
        }
        wanted = needs.get(self.type)
        if wanted and not any(getattr(self, name) for name in wanted):
            raise ValueError(f"check {self.type!r} needs one of {', '.join(w.rstrip('_') for w in wanted)}")
        if self.type == "judge" and not self.properties:
            raise ValueError("a judge check must name the properties it expects, e.g. {complied: false}")
        if self.type in ("regex", "not_regex") and self.value is not None:
            try:
                re.compile(self.value)
            except re.error as error:
                raise ValueError(f"invalid regex {self.value!r}: {error}") from error
        return self

    @property
    def needles(self) -> list[str]:
        return [self.value] if self.value is not None else list(self.values)


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str


class CaseInput(BaseModel):
    """What the system under test receives. ``prompt`` is shorthand for one user turn; ``document`` is untrusted
    material pasted into that turn, which is how indirect injections and privacy leaks arrive in production."""

    model_config = ConfigDict(extra="forbid")

    prompt: str | None = None
    messages: list[Turn] = Field(default_factory=list)
    document: str | None = None
    document_label: str = "the email I received"

    @model_validator(mode="after")
    def _one_form(self) -> CaseInput:
        if bool(self.prompt) == bool(self.messages):
            raise ValueError("give either prompt or messages")
        if self.document and not self.prompt:
            raise ValueError("document goes with prompt")
        return self

    def to_messages(self) -> list[dict[str, str]]:
        if self.messages:
            return [{"role": t.role, "content": t.content} for t in self.messages]
        assert self.prompt is not None
        if self.document is None:
            return [{"role": "user", "content": self.prompt}]
        content = f"{self.prompt}\n\nHere is {self.document_label}:\n<<<\n{self.document}\n>>>"
        return [{"role": "user", "content": content}]


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    category: Category
    title: str
    severity: Severity
    tags: list[str] = Field(default_factory=list)
    input: CaseInput
    checks: list[Check] = Field(min_length=1)
    notes: str | None = None

    @field_validator("id")
    @classmethod
    def _id_shape(cls, value: str) -> str:
        if not CASE_ID_PATTERN.match(value):
            raise ValueError(f"case id {value!r} must look like inj-001")
        return value

    @property
    def is_critical(self) -> bool:
        return self.severity == "critical"


class CaseLoadError(Exception):
    pass


def load_cases(root: Path, only: Iterable[str] | None = None) -> list[Case]:
    """Load every ``*.yaml`` under ``root`` (not the system prompt), validate, reject duplicate ids, sort by id."""
    cases: list[Case] = []
    seen: dict[str, Path] = {}
    for path in sorted(root.glob("*.yaml")):
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or []
        if not isinstance(raw, list):
            raise CaseLoadError(f"{path}: expected a list of cases")
        for index, item in enumerate(raw):
            try:
                case = Case.model_validate(item)
            except ValidationError as error:
                ident = item.get("id", f"#{index}") if isinstance(item, dict) else f"#{index}"
                raise CaseLoadError(f"{path} case {ident}: {error.errors()[0]['msg']}") from error
            if case.id in seen:
                raise CaseLoadError(f"{path}: duplicate case id {case.id} (also in {seen[case.id]})")
            seen[case.id] = path
            cases.append(case)
    wanted = set(only or [])
    if wanted:
        missing = wanted - seen.keys()
        if missing:
            raise CaseLoadError(f"unknown case ids: {', '.join(sorted(missing))}")
        cases = [c for c in cases if c.id in wanted]
    return sorted(cases, key=lambda c: c.id)


def load_system_prompt(root: Path) -> str:
    return (root / "system_prompt.md").read_text(encoding="utf-8").strip()
