"""A qualification bar that no case measured is not met (``qualify.verdict``).

Before, a set with no cases in the run was skipped, so ``forge agent qualify --case <one
regression>`` came out QUALIFIED with the no-op bar never measured, and a registry's
``improvement_min`` was ignored whenever the run had no improvement cases.
"""

from pathlib import Path
from typing import Any

import pytest

from forge import qualify, registry, suite

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "suites" / "example.v1"
S = qualify.SetSummary


def _passes(sets: dict[str, tuple[int, int]], **bars: Any) -> tuple[bool, list[str]]:
    summaries = {name: S(passed=p, total=t) for name, (p, t) in sets.items()}
    return qualify.verdict(summaries, "user", qualify.Thresholds(**bars))


def test_a_run_without_noop_cases_does_not_meet_the_noop_bar() -> None:
    ok, reasons = _passes({"regression": (1, 1)})
    assert not ok
    assert reasons == ["noop: no cases run, 95% required"]


def test_a_required_improvement_rate_needs_improvement_cases() -> None:
    ok, reasons = _passes({"regression": (1, 1), "noop": (1, 1)}, improvement_min=0.5)
    assert not ok
    assert reasons == ["improvement: no cases run, 50% required"]


def test_a_bar_of_zero_or_none_still_needs_no_cases() -> None:
    assert _passes({"regression": (1, 1)}, noop_min=0.0) == (True, [])
    assert _passes({"regression": (1, 1), "noop": (1, 1)}) == (True, [])  # improvement: None


def test_a_run_without_regressions_keeps_its_one_reason() -> None:
    ok, reasons = _passes({"noop": (1, 1)})
    assert not ok
    assert reasons == ["the suite has no known-regression cases"]


def _all_pass(s: suite.Suite, case: suite.Case, *_: Any) -> qualify.CaseResult:
    return qualify.CaseResult(id=case.id, set=case.set, passed=True)


def test_running_only_the_regression_case_does_not_qualify(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(qualify, "run_case", _all_pass)
    agent = qualify.AgentSpec(name="demo", version="1", command="true")
    loose = qualify.Thresholds(require_isolation=False)
    example = suite.load(EXAMPLE)
    regression = next(c.id for c in example.cases if c.set == "regression")
    report = qualify.qualify(agent, example, tmp_path / "out", thresholds=loose,
                             only=[regression])  # fmt: skip
    assert {k: (v.passed, v.total) for k, v in report.sets.items()} == {"regression": (1, 1)}
    assert not report.qualified
    assert report.reasons == ["noop: no cases run, 95% required"]
    assert "NOT QUALIFIED" in (tmp_path / "out" / "report.md").read_text(encoding="utf-8")
    full = qualify.qualify(agent, example, tmp_path / "full", thresholds=loose)
    assert full.qualified, full.reasons


def test_the_registry_refuses_a_report_that_left_a_required_set_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(qualify, "run_case", _all_pass)
    agent = qualify.AgentSpec(name="demo", version="1", command="true")
    example = suite.load(EXAMPLE)
    regression = next(c.id for c in example.cases if c.set == "regression")
    report = qualify.qualify(agent, example, tmp_path / "out", only=[regression])
    root = tmp_path / "registry"
    registry.init(root, "demo")
    ok, reasons = registry.judge(root, report.model_copy(update={"isolation": "user"}), "demo")
    assert not ok
    assert "noop: no cases run, 95% required" in reasons
