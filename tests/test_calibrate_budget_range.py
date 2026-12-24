"""The calibration review budget is a share of PRs, so anything else is refused.

``forge calibrate --budget 20`` (meant as 20%) used to put the threshold at the lowest
score: every held-out PR went to review, the catch rate read 100%, the go / no-go check
"half caught within budget" said yes, and the report said "review budget 2000%". A budget
of 0, below 0 or NaN put it at the highest score instead. ``forge proof-report`` passes
the same budget to the calibration in the published proof.
"""

import argparse
import math
import random
from pathlib import Path

import pytest

from forge import calibrate, cli, proof
from forge.backtest import Row

OUT_OF_RANGE = [20.0, 1.5, 0.0, -0.1, math.nan, math.inf]


def _rows(n: int = 300, seed: int = 11) -> list[Row]:
    """Rows with one predictive signal, enough positives to fit."""
    rng = random.Random(seed)  # noqa: S311 - test data
    rows = []
    for i in range(n):
        hot = rng.random()
        rows.append(Row(
            sha=f"{i:012d}", pr=f"#{i}", title="", lines_changed=rng.randint(1, 400),
            files_changed=1, churn=0, gate="pass", fingerprint="", merged_at=i,
            positive=rng.random() < 0.05 + 0.6 * hot**2, positive_any=False,
            signals={"risk": {"hot": {"raw": hot, "good": 0.0, "bad": 1.0}}},
        ))  # fmt: skip
    return rows


def _write_rows(path: Path) -> Path:
    path.write_text("".join(r.model_dump_json() + "\n" for r in _rows()), encoding="utf-8")
    return path


@pytest.mark.parametrize("budget", OUT_OF_RANGE)
def test_calibration_refuses_a_budget_that_isnt_a_share(budget: float) -> None:
    with pytest.raises(ValueError, match="review budget must be a share"):
        calibrate.run(_rows(), review_budget=budget)


@pytest.mark.parametrize("budget", OUT_OF_RANGE)
def test_proof_refuses_the_same_budgets(budget: float) -> None:
    with pytest.raises(ValueError, match="review budget must be a share"):
        proof.build(_rows(), review_budget=budget)


@pytest.mark.parametrize("budget", [0.05, 0.2, 1.0])
def test_shares_are_kept(budget: float) -> None:
    result = calibrate.run(_rows(), review_budget=budget)
    assert result.fitted and result.review_budget == budget


def test_check_budget_and_budget_arg_name_the_problem() -> None:
    assert calibrate.check_budget(0.2) == 0.2
    with pytest.raises(ValueError, match="got 20"):
        calibrate.check_budget(20)
    assert calibrate.budget_arg("0.25") == 0.25
    with pytest.raises(argparse.ArgumentTypeError, match="not a number: 'twenty'"):
        calibrate.budget_arg("twenty")
    with pytest.raises(argparse.ArgumentTypeError, match="0.2 for 20%"):
        calibrate.budget_arg("20")


@pytest.mark.parametrize("command", ["calibrate", "proof-report"])
def test_a_percentage_is_refused_before_anything_is_written(
    command: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = _write_rows(tmp_path / "backtest.jsonl")
    out = tmp_path / "out"
    with pytest.raises(SystemExit) as exit_info:
        cli.main([command, str(rows), "--budget", "20", "--out", str(out)])
    assert exit_info.value.code == 2
    assert "review budget must be a share" in capsys.readouterr().err
    assert not out.exists()


def test_calibrate_cli_still_writes_the_report_for_a_share(tmp_path: Path) -> None:
    rows = _write_rows(tmp_path / "backtest.jsonl")
    out = tmp_path / "cal"
    assert cli.main(["calibrate", str(rows), "--budget", "0.1", "--out", str(out)]) == 0
    assert "review budget 10%" in (out / "calibration.md").read_text(encoding="utf-8")
