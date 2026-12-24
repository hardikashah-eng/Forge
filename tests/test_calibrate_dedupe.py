"""`forge calibrate` counts each (repo, PR) once, as `forge proof-report` does."""

import json
import random
from pathlib import Path

from forge import calibrate, cli, proof
from forge.backtest import Row


def _rows(n: int = 600, repo: str = "", seed: int = 7) -> list[Row]:
    """One predictive signal; 45 positives, 26 of them in the oldest 60% (under the floor)."""
    rng = random.Random(seed)  # noqa: S311 - test data
    rows = []
    for i in range(n):
        hot = rng.random()
        rows.append(Row(
            sha=f"{i:012d}", pr=f"#{i}", title="", lines_changed=rng.randint(1, 400),
            files_changed=1, churn=0, gate="pass", fingerprint="", merged_at=i,
            positive=rng.random() < 0.02 + 0.5 * hot**3 and i % 2 == 0, positive_any=False,
            repo=repo, signals={"risk": {"hot": {"raw": hot, "good": 0.0, "bad": 1.0}}},
        ))  # fmt: skip
    return rows


def _write(path: Path, rows: list[Row]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(r.model_dump_json() + "\n" for r in rows), encoding="utf-8")
    return path


def _calibrate(tmp_path: Path, *files: Path) -> dict[str, object]:
    out = tmp_path / "calibration"
    assert cli.main(["calibrate", *map(str, files), "--out", str(out)]) == 0
    data: dict[str, object] = json.loads((out / "calibration.json").read_text(encoding="utf-8"))
    return data


def test_a_file_named_twice_counts_once_and_stays_under_the_floor(tmp_path: Path) -> None:
    rows = _rows()
    assert not calibrate.run(rows).fitted  # the floor refuses these rows on their own
    path = _write(tmp_path / "backtest.jsonl", rows)
    result = _calibrate(tmp_path, path, path)
    assert result["rows"] == 600 and result["positives"] == sum(r.positive for r in rows)
    assert result["fitted"] is False and "too few positive labels" in str(result["reason"])


def test_a_rerun_beside_a_partial_shard_counts_each_pr_once(tmp_path: Path) -> None:
    rows = _rows()
    partial = _write(tmp_path / "attempt-1" / "backtest.jsonl", rows[:250])
    rerun = _write(tmp_path / "attempt-2" / "backtest.jsonl", rows)
    result = _calibrate(tmp_path, partial, rerun)
    assert result["rows"] == 600 and result["split"] == [360, 120, 120]


def test_the_calibration_matches_the_proof_reports_on_the_same_files(tmp_path: Path) -> None:
    path = _write(tmp_path / "backtest.jsonl", _rows())
    report = proof.build(proof.load([path, path])).calibration.model_dump(mode="json")
    assert _calibrate(tmp_path, path, path) == report


def test_the_same_commit_in_two_repos_is_two_prs(tmp_path: Path) -> None:
    fork = _write(tmp_path / "fork" / "backtest.jsonl", _rows(100, repo="fork"))
    upstream = _write(tmp_path / "upstream" / "backtest.jsonl", _rows(100, repo="upstream"))
    assert _calibrate(tmp_path, fork, upstream)["rows"] == 200
