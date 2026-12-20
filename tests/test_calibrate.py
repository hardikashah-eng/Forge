"""Calibration: fit on old PRs, choose thresholds, evaluate once on the newest."""

import random
from pathlib import Path

import pytest

from forge import backtest, calibrate, cli
from forge.backtest import Row
from tests.test_outcomes import history  # noqa: F401 - a fixture

__all__ = ["history"]


def _rows(n: int = 600, seed: int = 7) -> list[Row]:
    """A predictive signal ("hot"), a useless one ("noise"), and size."""
    rng = random.Random(seed)  # noqa: S311 - test data
    rows = []
    for i in range(n):
        hot, noise, lines = rng.random(), rng.random(), rng.randint(1, 400)
        p = 0.02 + 0.5 * hot**3
        rows.append(Row(
            sha=f"{i:012d}", pr=f"#{i}", title="", lines_changed=lines, files_changed=1,
            churn=0, gate="pass", fingerprint="", merged_at=i, positive=rng.random() < p,
            positive_any=False,
            signals={"risk": {"hot": {"raw": hot, "good": 0.0, "bad": 1.0},
                              "noise": {"raw": noise, "good": 0.0, "bad": 1.0}}},
        ))  # fmt: skip
    return rows


def test_fit_keeps_signals_that_predict_and_drops_the_rest() -> None:
    result = calibrate.run(_rows(), review_budget=0.2)
    assert result.fitted and result.split == (360, 120, 120)
    dim = result.dimensions[0]
    weights = {s.id: s.proposed_weight for s in dim.signals}
    assert weights["hot"] > 0.8 and weights["noise"] < 0.2
    assert dim.test_auc is not None and dim.size_auc is not None
    assert dim.test_auc > dim.size_auc
    assert dim.test_review_load is not None and dim.test_review_load <= 0.3
    assert set(result.go) == {"auc_at_least_0.70", "lift_over_size_0.05_ci_excludes_0",
                              "half_caught_within_budget"}  # fmt: skip


def test_the_result_is_reproducible() -> None:
    first = calibrate.run(_rows()).model_dump()
    assert first == calibrate.run(_rows()).model_dump()


def test_too_few_positives_are_refused_with_diagnostics() -> None:
    rows = [r.model_copy(update={"positive": r.positive and i % 10 == 0})
            for i, r in enumerate(_rows())]  # fmt: skip
    result = calibrate.run(rows)
    assert not result.fitted and "too few positive labels" in result.reason
    assert result.dimensions[0].signals[0].auc is not None
    assert "Not fitted" in calibrate.markdown(result)


def test_backtest_rows_carry_signals_and_the_cli_writes_a_report(
    history: tuple[Path, dict[str, str]],
    tmp_path: Path,  # noqa: F811
) -> None:
    repo, _ = history
    rows, _ = backtest.run(repo, 20, runs=1, only=["risk", "complexity"])
    assert all("risk" in r.signals and r.merged_at for r in rows)
    out = tmp_path / "bt"
    backtest.write(rows, backtest.metrics(rows), out, "t")
    report = tmp_path / "cal"
    assert cli.main(["calibrate", str(out / "backtest.jsonl"), "--out", str(report)]) == 0
    assert "Calibration proposal" in (report / "calibration.md").read_text()


def test_rows_without_signals_are_rejected(tmp_path: Path) -> None:
    old = tmp_path / "old.jsonl"
    old.write_text(_rows(1)[0].model_copy(update={"signals": {}}).model_dump_json() + "\n")
    assert cli.main(["calibrate", str(old), "--out", str(tmp_path / "c")]) == 2


@pytest.mark.parametrize("budget", [0.1, 0.3])
def test_threshold_respects_the_budget(budget: float) -> None:
    dim = calibrate.run(_rows(), review_budget=budget).dimensions[0]
    assert dim.test_review_load is not None and dim.test_review_load <= budget + 0.1
