"""``forge calibrate --min-positives``: never a "fitted" proposal on a split with no positives."""

from pathlib import Path

import pytest

from forge import calibrate, cli
from forge.backtest import Row


def _rows(fit_positives: int, n: int = 100) -> list[Row]:
    """``n`` PRs; ``fit_positives`` positives among the oldest, 10 among the newest 20%."""
    rows = []
    for i in range(n):
        newest = i >= n * 0.8
        positive = (newest and i % 2 == 0) or i < fit_positives
        rows.append(Row(
            sha=f"{i:012d}", pr=f"#{i}", title="", lines_changed=10 + i, files_changed=1,
            churn=0, gate="pass", fingerprint="", merged_at=i, positive=positive,
            positive_any=positive,
            signals={"risk": {"hot": {"raw": float(i % 7), "good": 0.0, "bad": 6.0}}},
        ))  # fmt: skip
    return rows


@pytest.mark.parametrize("min_positives", [0, -5])
def test_no_fit_without_a_positive_in_the_fit_split(min_positives: int) -> None:
    result = calibrate.run(_rows(fit_positives=0), min_positives=min_positives)
    assert not result.fitted
    assert "0 in the fit split" in result.reason and "need 1 and 5" in result.reason
    assert result.go == {}


def test_one_positive_is_enough_when_asked_for() -> None:
    result = calibrate.run(_rows(fit_positives=1), min_positives=1)
    assert result.fitted and result.reason == ""


def _write(tmp_path: Path) -> Path:
    path = tmp_path / "backtest.jsonl"
    path.write_text("".join(r.model_dump_json() + "\n" for r in _rows(0)), encoding="utf-8")
    return path


@pytest.mark.parametrize("value", ["0", "-3", "two"])
def test_cli_refuses_a_minimum_below_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], value: str
) -> None:
    rows, out = _write(tmp_path), tmp_path / "out"
    with pytest.raises(SystemExit) as exc:
        cli.main(["calibrate", str(rows), f"--min-positives={value}", "--out", str(out)])
    assert exc.value.code == 2
    assert "--min-positives" in capsys.readouterr().err
    assert not out.exists()


def test_cli_takes_a_minimum_of_one(tmp_path: Path) -> None:
    out = tmp_path / "out"
    code = cli.main(["calibrate", str(_write(tmp_path)), "--min-positives", "1", "--out", str(out)])
    assert code == 0
    assert "**Not fitted:**" in (out / "calibration.md").read_text(encoding="utf-8")
