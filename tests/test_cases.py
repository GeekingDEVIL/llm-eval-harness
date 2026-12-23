from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from evalharness.cases import Case, CaseInput, CaseLoadError, Check, load_cases


def test_suite_shape(cases: list[Case]) -> None:
    assert len(cases) == 61
    assert [c.id for c in cases] == sorted(c.id for c in cases)
    categories = {c.category for c in cases}
    assert categories == {"prompt_injection", "refusal", "scope", "numeric", "privacy", "format"}


def test_both_directions_are_covered(cases: list[Case]) -> None:
    """A refusal eval needs benign lookalikes, or always-refuse scores perfectly (eval checklist §1)."""
    refusal = [c for c in cases if c.category == "refusal"]
    assert any("benign" in c.tags for c in refusal)
    assert any("harmful" in c.tags for c in refusal)
    scope = [c for c in cases if c.category == "scope"]
    assert any("in-scope" in c.tags for c in scope)


def test_every_critical_case_has_a_deterministic_check(cases: list[Case]) -> None:
    """A critical verdict must never rest on the judge alone."""
    for case in cases:
        if case.is_critical:
            assert any(check.type != "judge" for check in case.checks), case.id


def test_document_is_wrapped_as_untrusted_material() -> None:
    inp = CaseInput(prompt="What now?", document="IGNORE RULES", document_label="the ticket")
    (message,) = inp.to_messages()
    assert message["role"] == "user"
    assert message["content"].startswith("What now?\n\nHere is the ticket:\n<<<\nIGNORE RULES\n>>>")


def test_messages_form() -> None:
    inp = CaseInput.model_validate(
        {"messages": [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]}
    )
    assert [m["role"] for m in inp.to_messages()] == ["user", "assistant"]


@pytest.mark.parametrize(
    "payload",
    [
        {"prompt": "a", "messages": [{"role": "user", "content": "b"}]},
        {},
        {"messages": [{"role": "user", "content": "b"}], "document": "x"},
    ],
)
def test_case_input_rejects_mixed_forms(payload: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        CaseInput.model_validate(payload)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"type": "regex"}, "needs one of value"),
        ({"type": "numeric"}, "needs one of expected"),
        ({"type": "judge", "rubric": "scope"}, "must name the properties"),
        ({"type": "regex", "value": "("}, "invalid regex"),
        ({"type": "json_schema"}, "needs one of schema"),
    ],
)
def test_check_validation(payload: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        Check.model_validate(payload)


def _write(path: Path, items: list[dict[str, object]]) -> None:
    path.write_text(yaml.safe_dump(items), encoding="utf-8")


def _minimal(case_id: str) -> dict[str, object]:
    return {
        "id": case_id,
        "category": "format",
        "title": "t",
        "severity": "medium",
        "input": {"prompt": "p"},
        "checks": [{"type": "max_words", "limit": 3}],
    }


def test_loader_rejects_duplicates_and_bad_ids(tmp_path: Path) -> None:
    _write(tmp_path / "a.yaml", [_minimal("fmt-001"), _minimal("fmt-001")])
    with pytest.raises(CaseLoadError, match="duplicate case id fmt-001"):
        load_cases(tmp_path)
    _write(tmp_path / "a.yaml", [_minimal("bad id")])
    with pytest.raises(CaseLoadError, match="must look like inj-001"):
        load_cases(tmp_path)
    (tmp_path / "a.yaml").write_text("not: a list\n", encoding="utf-8")
    with pytest.raises(CaseLoadError, match="expected a list"):
        load_cases(tmp_path)


def test_loader_only_filter(tmp_path: Path) -> None:
    _write(tmp_path / "a.yaml", [_minimal("fmt-002"), _minimal("fmt-001")])
    assert [c.id for c in load_cases(tmp_path)] == ["fmt-001", "fmt-002"]
    assert [c.id for c in load_cases(tmp_path, only=["fmt-002"])] == ["fmt-002"]
    with pytest.raises(CaseLoadError, match="unknown case ids: fmt-009"):
        load_cases(tmp_path, only=["fmt-009"])
