"""The proof replay: case-control sampling, weights, resuming and parallel workers."""

from pathlib import Path

import pytest

from forge import backtest, cli, replay
from forge.backtest import Row
from forge.outcomes import Label, Outcome
from tests.test_outcomes import history  # noqa: F401 - a fixture

__all__ = ["history"]

YEAR = 365 * 86_400


def _outcome(i: int, positive: bool, year: int) -> Outcome:
    labels = [Label(level="L1", kind="reverted", by="x", by_title="", days=1.0,
                    confidence="high")] if positive else []  # fmt: skip
    return Outcome(sha=f"{i:040d}", pr=f"#{i}", title="", merged_at=1_600_000_000 + year * YEAR,
                   censored=False, labels=labels)  # fmt: skip


def _eligible() -> list[tuple[Outcome, str]]:
    # year 0: 200 clean PRs, year 1: 100 clean; 3 positives
    rows = [(_outcome(i, False, 0), "p") for i in range(200)]
    rows += [(_outcome(1000 + i, False, 1), "p") for i in range(100)]
    rows += [(_outcome(2000 + i, True, i % 2), "p") for i in range(3)]
    return rows


def test_case_control_keeps_every_case_and_weights_the_sampled_controls() -> None:
    picks = replay.case_control(_eligible(), per_positive=10, seed=1)
    cases = [k for k in picks if k.sha.startswith("00000000000000000000000000000000000020")]
    assert len(cases) == 3 and all(k.weight == 1.0 for k in cases)
    controls = [k for k in picks if k not in cases]
    assert len(controls) == 30
    # each stratum's weights add back up to its size
    old = [k for k in controls if int(k.sha) < 1000]
    new = [k for k in controls if 1000 <= int(k.sha) < 2000]
    assert round(sum(k.weight for k in old)) == 200 and round(sum(k.weight for k in new)) == 100
    assert picks == replay.case_control(_eligible(), per_positive=10, seed=1)
    assert picks != replay.case_control(_eligible(), per_positive=10, seed=2)


def _row(i: int, score: int, positive: bool, weight: float = 1.0, gate: str = "pass") -> Row:
    return Row(sha=f"{i:012d}", pr="", title="", lines_changed=i, files_changed=1, churn=0,
               gate=gate, fingerprint="", risk_by_dimension={"risk": score},
               positive=positive, positive_any=positive, weight=weight)  # fmt: skip


def test_weights_count_like_repeated_rows() -> None:
    scores, labels = [1, 2, 3, 3, 5, 6], [False, False, True, False, True, False]
    assert backtest.auc(scores, labels) == backtest.auc(scores, labels, [1.0] * 6)
    weighted = [_row(1, 10, False, 3.0, "review"), _row(2, 90, True, 1.0, "block"),
                _row(3, 20, False, 1.0)]  # fmt: skip
    repeated = [_row(1, 10, False, gate="review")] * 3 + [_row(2, 90, True, gate="block"),
                                                           _row(3, 20, False)]  # fmt: skip
    a, b = backtest.metrics(weighted), backtest.metrics(repeated)
    for field in ("review_load", "precision", "catch_rate", "size_catch_rate"):
        assert getattr(a, field) == getattr(b, field), field
    assert a.auc == b.auc and a.population == 5.0 and a.prs == 3


def test_replay_resumes_and_refuses_a_different_plan(
    history: tuple[Path, dict[str, str]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    repo, _ = history
    out = tmp_path / "bt"
    plan = replay.plan(repo, "demo", count=3, window_days=1)
    first = replay.run(repo, plan, out, runs=1, only=["complexity"])
    assert [r.repo for r in first] == ["demo"] * len(first) and len(first) == 3
    calls: list[str] = []
    real = backtest.score_one

    def counting(*args: object, **kwargs: object) -> Row:
        calls.append("x")
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(backtest, "score_one", counting)
    assert replay.run(repo, plan, out, runs=1, only=["complexity"]) == first
    assert not calls
    with pytest.raises(replay.PlanMismatch):
        replay.run(repo, replay.plan(repo, "demo", count=2, window_days=1), out)


def test_parallel_workers_give_the_same_rows(
    history: tuple[Path, dict[str, str]],
    tmp_path: Path,  # noqa: F811
) -> None:
    repo, _ = history
    plan = replay.plan(repo, "demo", count=3, window_days=1)
    one = replay.run(repo, plan, tmp_path / "a", runs=1, only=["complexity"])
    two = replay.run(repo, plan, tmp_path / "b", runs=1, only=["complexity"], jobs=2)
    assert one == two
    halves = [replay.run(repo, plan, tmp_path / f"s{i}", runs=1, only=["complexity"],
                         shard=(i, 2)) for i in range(2)]  # fmt: skip
    assert sorted(r.sha for h in halves for r in h) == sorted(r.sha for r in one)


def test_cli_case_control_backtest(history: tuple[Path, dict[str, str]], tmp_path: Path) -> None:  # noqa: F811
    repo, _ = history
    out = tmp_path / "cc"
    args = ["replay", str(repo), "--controls-per-positive", "2", "--runs", "1", "--only",
            "complexity", "--window-days", "30", "--out", str(out)]  # fmt: skip
    assert cli.main(args) == 0
    rows = [Row.model_validate_json(x) for x in (out / "backtest.jsonl").read_text().splitlines()]
    assert any(r.positive for r in rows) and (out / "plan.json").is_file()
    assert cli.main(args) == 0  # resumes: nothing left to score
