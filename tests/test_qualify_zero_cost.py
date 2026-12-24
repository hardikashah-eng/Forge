"""A run priced at exactly $0 still reports its cost per solved case."""

from __future__ import annotations

from forge import meter, qualify


def _case(case_id: str, passed: bool, cost: float | None, note: str) -> qualify.CaseResult:
    priced = cost is not None
    effort = meter.Effort(
        cost_usd=cost, cost_note=note, pricing_as_of="2026-12-18" if priced else None
    )
    return qualify.CaseResult(id=case_id, set="regression", passed=passed, effort=effort)


def _effort(cases: list[qualify.CaseResult]) -> qualify.EffortSummary:
    return qualify.summarize(cases)[1]


def _report(cases: list[qualify.CaseResult]) -> qualify.Report:
    sets, effort, medians = qualify.summarize(cases)
    return qualify.Report(
        agent=qualify.AgentSpec(name="local", version="1", command="true"),
        suite={"name": "s", "version": 1, "fingerprint": "f" * 64},
        isolation="user",
        started="2026-12-24T00:00:00Z",
        cases=cases,
        sets=sets,
        effort=effort,
        scorecard_medians=medians,
        thresholds=qualify.Thresholds(),
        qualified=True,
        reasons=[],
    )


def test_a_run_priced_at_zero_costs_zero_per_solved_case() -> None:
    cases = [_case("a", True, 0.0, "priced"), _case("b", False, 0.0, "priced")]
    effort = _effort(cases)
    assert effort.total_cost_usd == 0.0
    assert effort.cost_per_solved_case_usd == 0.0


def test_the_report_shows_zero_per_solved_case() -> None:
    text = qualify.markdown(_report([_case("a", True, 0.0, "priced")]))
    assert "cost $0.0000, $0.0000 per solved case" in text


def test_a_zero_from_unpriced_models_stays_unknown() -> None:
    note = "partial: no price for local-model"
    effort = _effort([_case("a", True, 0.0, note), _case("b", True, 0.0, note)])
    assert effort.cost_per_solved_case_usd is None


def test_a_paid_run_is_unchanged() -> None:
    cases = [_case("a", True, 0.5, "priced"), _case("b", False, 0.25, "priced")]
    assert _effort(cases).cost_per_solved_case_usd == 0.75


def test_no_solved_case_or_no_price_gives_no_per_solved_cost() -> None:
    assert _effort([_case("a", False, 0.0, "priced")]).cost_per_solved_case_usd is None
    unpriced = _case("a", True, None, "not priced: no pricing file")
    assert _effort([unpriced]).cost_per_solved_case_usd is None
