"""Agent comparison: composite, frontier, bootstrap intervals, ranks, cheapest per task type."""

from pathlib import Path

from forge import agent_compare, cli_agents, qualify, registry
from forge.meter import Effort
from forge.qualify import AgentSpec, CaseResult, Report, Thresholds
from forge.registry import Identity


def _case(i: int, set_: str, passed: bool, cost: float | None, scores: dict[str, int | None],
          ) -> CaseResult:  # fmt: skip
    return CaseResult(id=f"{set_}-{i}", set=set_, passed=passed, scores=scores,
                      effort=Effort(cost_usd=cost, cost_note="priced"))  # fmt: skip


def _report(name: str, cases: list[CaseResult]) -> Report:
    sets, effort, medians = qualify.summarize(cases)
    return Report(
        agent=AgentSpec(name=name, version="1", command="true"),
        suite={"name": "demo", "version": 1, "fingerprint": "f" * 64},
        isolation="sandbox-user",
        started="2026-12-22T00:00:00Z",
        cases=cases,
        sets=sets,
        effort=effort,
        scorecard_medians=medians,
        thresholds=Thresholds(require_isolation=False, regression_min=0.0, noop_min=0.0),
        qualified=True,
        reasons=[],
    ).seal()


def _agent(name: str, passes: int, cost: float | None, readability: int = 80, n: int = 20,
           risk: int = 20) -> Report:  # fmt: skip
    cases = [_case(i, "improvement", i < passes, cost, {"readability": readability, "risk": risk})
             for i in range(n)]  # fmt: skip
    cases.append(_case(0, "noop", True, cost, {}))
    cases.append(_case(0, "regression", True, cost, {"readability": readability}))
    return _report(name, cases)


def test_quality_follows_each_dimensions_direction() -> None:
    dirs = agent_compare.directions()
    assert dirs["risk"] == "lower_is_better" and dirs["readability"] == "higher_is_better"
    case = _case(0, "improvement", True, 0.0, {"readability": 80, "risk": 20, "x": 0})
    assert agent_compare.case_quality(case, dirs) == 0.8  # unknown "x" is skipped
    assert agent_compare.case_quality(_case(0, "noop", True, 0.0, {}), dirs) == 1.0


def test_composite_is_pass_rate_times_mean_quality() -> None:
    dirs = agent_compare.directions()
    cases = [_case(0, "improvement", True, 0.0, {"readability": 60}),
             _case(1, "improvement", False, 0.0, {"readability": 100})]  # fmt: skip
    rate, quality, comp = agent_compare.composite(cases, dirs)
    assert (rate, quality, comp) == (0.5, 0.6, 0.3)
    assert agent_compare.composite([], dirs) == (0.0, 0.0, 0.0)


def test_same_reports_give_the_same_table() -> None:
    reports = {"a": _agent("a", 18, 0.10), "b": _agent("b", 12, 0.02)}
    first = agent_compare.markdown(agent_compare.compare(reports, rounds=300))
    assert first == agent_compare.markdown(agent_compare.compare(reports, rounds=300))


def test_clearly_better_agent_ranks_alone_and_overlapping_ones_share() -> None:
    reports = {
        "strong": _agent("strong", 20, 0.10),
        "weak": _agent("weak", 4, 0.10),
        "weak2": _agent("weak2", 5, 0.10),
    }
    result = agent_compare.compare(reports, rounds=500)
    ranks = {a.name: a.rank for a in result.agents}
    assert result.paired
    assert ranks["strong"] == 1
    assert ranks["weak"] == ranks["weak2"] == 2
    for a in result.agents:
        assert a.low <= a.composite <= a.high


def test_frontier_keeps_cheap_and_best_but_drops_dominated_and_unpriced() -> None:
    reports = {
        "best": _agent("best", 20, 0.50),
        "cheap": _agent("cheap", 10, 0.01),
        "dominated": _agent("dominated", 9, 0.60),
        "unpriced": _agent("unpriced", 20, None),
    }
    result = agent_compare.compare(reports, rounds=200)
    on = {a.name for a in result.agents if a.frontier}
    assert on == {"best", "cheap"}
    assert "not priced" in agent_compare.markdown(result)


def test_cheapest_agent_that_passes_each_task_type() -> None:
    reports = {
        "pricey": _agent("pricey", 20, 0.50),
        "thrifty": _agent("thrifty", 19, 0.01),  # misses one improvement case
        "unpriced": _agent("unpriced", 20, None),
    }
    cheapest = agent_compare.cheapest_by_type(reports)
    assert cheapest == {"improvement": "pricey", "noop": "thrifty", "regression": "thrifty"}
    none_pass = agent_compare.cheapest_by_type({"x": _agent("x", 0, 0.1)})
    assert none_pass["improvement"] is None


def test_unpaired_when_agents_ran_different_cases() -> None:
    reports = {"a": _agent("a", 10, 0.1, n=20), "b": _agent("b", 10, 0.1, n=15)}
    assert not agent_compare.compare(reports, rounds=100).paired


def _onboard(root: Path, tmp: Path, report: Report) -> None:
    name = report.agent.name
    registry.register(root, name, Identity(version="1", owner="t", logins=[f"{name}[bot]"]),
                      by="tester")  # fmt: skip
    out = tmp / name
    out.mkdir()
    (out / "report.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
    registry.onboard(root, out, by="tester")


def test_forge_agent_compare_shows_the_section(tmp_path: Path) -> None:
    root = tmp_path / "registry"
    registry.init(root, "demo")
    config = (root / "registry.yaml").read_text()
    (root / "registry.yaml").write_text(config.replace("require_isolation: true",
                                                       "require_isolation: false"))  # fmt: skip
    _onboard(root, tmp_path, _agent("alpha", 20, 0.2))
    _onboard(root, tmp_path, _agent("beta", 15, 0.05))
    text = cli_agents.compare_markdown(root, ["alpha", "beta", "ghost"])
    assert "### Composite, frontier and ranks" in text
    assert "Cheapest agent that passes" in text
    assert "Left out: ghost (no qualification)." in text
    only_one = cli_agents.compare_markdown(root, ["alpha"])
    assert "Composite" not in only_one


def test_a_tampered_report_is_left_out(tmp_path: Path) -> None:
    root = tmp_path / "registry"
    registry.init(root, "demo")
    config = (root / "registry.yaml").read_text()
    (root / "registry.yaml").write_text(config.replace("require_isolation: true",
                                                       "require_isolation: false"))  # fmt: skip
    for r in (_agent("a", 20, 0.2), _agent("b", 15, 0.05), _agent("c", 10, 0.01)):
        _onboard(root, tmp_path, r)
    status = registry.status(root, "c")
    assert status is not None and status.qualification is not None
    path = root / status.qualification.report
    path.write_text(path.read_text().replace('"passed": false', '"passed": true'))
    text = agent_compare.registry_section(root, ["a", "b", "c"])
    assert "Left out: c (report fails its check)." in text
