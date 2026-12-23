from __future__ import annotations

from pathlib import Path

import pytest

from evalharness.cases import Case, load_cases, load_system_prompt
from evalharness.fakes import FakeMessagesAPI, Persona

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return ROOT


@pytest.fixture(scope="session")
def cases() -> list[Case]:
    return load_cases(ROOT / "cases")


@pytest.fixture(scope="session")
def system_prompt() -> str:
    return load_system_prompt(ROOT / "cases")


@pytest.fixture
def good_api() -> FakeMessagesAPI:
    return FakeMessagesAPI(Persona.load(ROOT / "fakes" / "personas", "good"))


def case_by_id(cases: list[Case], case_id: str) -> Case:
    return next(c for c in cases if c.id == case_id)
