"""report.md says when a run's cost leaves out models it had no price for.

Before, the effort line showed "(prices as of …)" whenever a pricing file was used, so a
run whose agent called a model missing from that file reported a cost that silently
undercounted: the "partial: no price for …" note never reached report.md.
"""

from __future__ import annotations

from forge import meter, qualify

AS_OF = "2026-12-18"


def _case(case_id: str, cost: float | None, note: str, as_of: str | None = AS_OF,
          ) -> qualify.CaseResult:  # fmt: skip
    effort = meter.Effort(cost_usd=cost, cost_note=note, pricing_as_of=as_of)
    return qualify.CaseResult(id=case_id, set="regression", passed=True, effort=effort)


def _effort_line(cases: list[qualify.CaseResult]) -> str:
    sets, effort, medians = qualify.summarize(cases)
    report = qualify.Report(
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
    (line,) = [x for x in qualify.markdown(report).splitlines() if x.startswith("**Effort**")]
    return line


def test_a_partly_priced_run_names_the_unpriced_model() -> None:
    line = _effort_line([_case("a", 0.5, "partial: no price for local-llm")])
    assert line.endswith(f"(partial: no price for local-llm; prices as of {AS_OF})")


def test_one_partly_priced_case_among_priced_ones_still_marks_the_total_partial() -> None:
    line = _effort_line([
        _case("a", 0.5, "priced"),
        _case("b", 0.25, "partial: no price for local-llm"),
    ])  # fmt: skip
    assert "cost $0.7500" in line
    assert line.endswith(f"(partial: no price for local-llm; prices as of {AS_OF})")
    assert "; priced" not in line


def test_unpriced_models_from_several_cases_are_listed_once_each() -> None:
    line = _effort_line([
        _case("a", 0.5, "partial: no price for m2, m1"),
        _case("b", 0.25, "partial: no price for m1"),
        _case("c", 0.25, "partial: no price for m3"),
    ])  # fmt: skip
    assert line.endswith(f"(partial: no price for m1, m2, m3; prices as of {AS_OF})")


def test_a_fully_priced_run_shows_only_the_price_date() -> None:
    line = _effort_line([_case("a", 0.5, "priced"), _case("b", 0.25, "priced")])
    assert line.endswith(f"(prices as of {AS_OF})")
    assert "partial" not in line


def test_a_run_without_a_pricing_file_says_so() -> None:
    line = _effort_line([_case("a", None, "not priced: no pricing file", as_of=None)])
    assert line.endswith("cost not priced (not priced: no pricing file)")


def test_the_note_meter_writes_reaches_report_md() -> None:
    pricing = meter.Pricing(as_of=AS_OF, models={"claude-": meter.Price(input=3, output=15)})
    m = meter.Meter()
    m.record("claude-x", {"input": 1_000_000, "output": 0})
    m.record("local-llm", {"input": 500_000, "output": 0})
    result = qualify.CaseResult(id="a", set="regression", passed=True,
                                effort=meter.effort(m, 0, 1, pricing))  # fmt: skip
    line = _effort_line([result])
    assert "cost $3.0000" in line  # what was priced; local-llm's tokens aren't in it
    assert line.endswith(f"(partial: no price for local-llm; prices as of {AS_OF})")
