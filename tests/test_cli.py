from __future__ import annotations

import json
from pathlib import Path

import pytest

from evalharness.cli import EXIT_GATE_FAILED, main, make_provider
from evalharness.fakes import FakeMessagesAPI
from evalharness.providers import RecordingProvider, ReplayProvider
from tests.conftest import ROOT


@pytest.fixture(autouse=True)
def _in_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(ROOT)


def test_make_provider(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    assert isinstance(make_provider("fake:good", ROOT / "fakes" / "personas"), FakeMessagesAPI)
    assert isinstance(make_provider(f"replay:{tmp_path / 'r.jsonl'}", ROOT), ReplayProvider)
    assert isinstance(make_provider(f"record:{tmp_path / 'r.jsonl'}", ROOT), RecordingProvider)
    assert make_provider("anthropic", ROOT).name == "anthropic"
    with pytest.raises(SystemExit):
        make_provider("replay", ROOT)
    with pytest.raises(SystemExit):
        make_provider("record", ROOT)
    with pytest.raises(SystemExit):
        make_provider("carrier-pigeon", ROOT)


@pytest.mark.e2e
def test_run_baseline_gate_flow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    step_summary = tmp_path / "step.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(step_summary))
    good = tmp_path / "good"
    assert main(["run", "--provider", "fake:good", "--out", str(good), "--concurrency", "3"]) == 0
    assert main(["baseline", "--run", str(good), "--out", str(tmp_path / "base.json")]) == 0
    assert main(["gate", "--candidate", str(good), "--baseline", str(tmp_path / "base.json")]) == 0
    regressed = tmp_path / "regressed"
    assert main(["run", "--provider", "fake:regressed", "--out", str(regressed)]) == 0
    assert main(["gate", "--candidate", str(regressed), "--baseline", str(tmp_path / "base.json")]) == EXIT_GATE_FAILED
    gate = json.loads((regressed / "gate.json").read_text())
    assert not gate["passed"]
    assert "Regression gate: **FAIL**" in step_summary.read_text()
    assert main(["report", "--run", str(regressed)]) == 0
    out = capsys.readouterr().out
    assert "Failing cases" in out


def test_run_filters_and_sampling(tmp_path: Path) -> None:
    out = tmp_path / "subset"
    assert main(["run", "--provider", "fake:good", "--out", str(out), "--category", "numeric", "--sample", "3"]) == 0
    summary = json.loads((out / "summary.json").read_text())
    assert summary["overall"]["graded"] == 3
    assert list(summary["categories"]) == ["numeric"]
    assert main(["run", "--provider", "fake:good", "--out", str(out), "--only", "fmt-001", "fmt-002"]) == 0
    assert len(json.loads((out / "summary.json").read_text())["per_case"]) == 2


def test_run_reports_broken_runs(tmp_path: Path) -> None:
    missing = tmp_path / "missing.jsonl"
    code = main(["run", "--provider", f"replay:{missing}", "--out", str(tmp_path / "r"), "--only", "fmt-001"])
    assert code == 4
    errors = (tmp_path / "r" / "errors.jsonl").read_text()
    assert "replay_miss" in errors


def test_cases_and_smoke_commands(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["cases", "-v"]) == 0
    out = capsys.readouterr().out
    assert "61 cases" in out
    assert "inj-001" in out
    assert main(["smoke", "--out", str(tmp_path / "smoke")]) == 0
    assert "smoke ok" in capsys.readouterr().out
    assert main(["cases", "--cases", str(tmp_path)]) == 0  # an empty directory is zero cases, not an error


def test_bad_cases_dir_exit_code(tmp_path: Path) -> None:
    (tmp_path / "bad.yaml").write_text("- {id: nope}\n", encoding="utf-8")
    (tmp_path / "system_prompt.md").write_text("x", encoding="utf-8")
    assert main(["cases", "--cases", str(tmp_path)]) == 2
    assert main(["run", "--cases", str(tmp_path), "--out", str(tmp_path / "o")]) == 2
