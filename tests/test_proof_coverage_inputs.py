"""``forge proof-coverage`` names the file it can't read and exits 2, instead of a traceback."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from forge import cli, proof
from forge.backtest import Row


def _row(i: int, repo: str = "a/one") -> str:
    return Row(
        sha=f"{i:012d}", pr=f"#{i}", title="", lines_changed=10, files_changed=1, churn=0,
        gate="pass", fingerprint="", risk_by_dimension={"risk": 10}, merged_at=i,
        positive=False, positive_any=False, repo=repo, weight=1.0,
    ).model_dump_json()  # fmt: skip


def _shard(root: Path, plan: str | bytes, rows: str | bytes | None = None) -> Path:
    shard = root / "s0"
    shard.mkdir(parents=True)
    plan_file = shard / "plan.json"
    if isinstance(plan, bytes):
        plan_file.write_bytes(plan)
    else:
        plan_file.write_text(plan, encoding="utf-8")
    if rows is not None:
        out = shard / "backtest.jsonl"
        out.write_bytes(rows) if isinstance(rows, bytes) else out.write_text(rows)
    return shard


def _good_plan(picks: int = 2) -> str:
    return json.dumps({"repo": "a/one", "picks": [{}] * picks})


def _error(root: Path, capsys: pytest.CaptureFixture[str]) -> str:
    """Run the command, check it exits 2 with nothing on stdout, return its one error line."""
    assert cli.main(["proof-coverage", str(root)]) == 2
    out, err = capsys.readouterr()
    assert out == ""  # nothing is appended to the report
    assert err.startswith("forge: ") and err.count("\n") == 1
    assert "Traceback" not in err
    return err


@pytest.mark.parametrize(
    ("plan", "expected"),
    [
        (json.dumps({"picks": []}), 'missing field "repo"'),
        (json.dumps({"repo": "a/one"}), 'missing field "picks"'),
        (json.dumps([{"repo": "a/one"}]), "expected a JSON object, got an array"),
        (json.dumps("a/one"), "expected a JSON object, got a string"),
        (json.dumps({"repo": 7, "picks": []}), 'field "repo" must be a string, got a number'),
        (json.dumps({"repo": "a/one", "picks": 5}), 'field "picks" must be an array, got a number'),
        (json.dumps({"repo": "a/one", "picks": None}), 'field "picks" must be an array, got null'),
        ('{\n "repo": "a/one",\n bad\n}', ":3: not valid JSON"),
        ("", ":1: not valid JSON"),
    ],
)
def test_a_bad_plan_names_the_file_and_field(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], plan: str, expected: str
) -> None:
    shard = _shard(tmp_path, plan)
    err = _error(tmp_path, capsys)
    assert f"{shard / 'plan.json'}" in err
    assert expected in err


def test_a_plan_that_is_not_utf8(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    shard = _shard(tmp_path, b'{"repo": "\xff"}')
    assert _error(tmp_path, capsys) == f"forge: {shard / 'plan.json'}: not UTF-8 text\n"


def test_a_plan_that_is_a_directory(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "s0" / "plan.json").mkdir(parents=True)
    err = _error(tmp_path, capsys)
    assert f"{tmp_path / 's0' / 'plan.json'}: cannot read the plan" in err


def test_a_missing_root_is_an_error_not_an_empty_table(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "replays"
    assert _error(missing, capsys) == f"forge: {missing}: not a directory of replay shards\n"
    a_file = tmp_path / "plan.json"
    a_file.write_text(_good_plan())
    assert "not a directory" in _error(a_file, capsys)


def test_a_bad_row_names_the_file_and_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    shard = _shard(tmp_path, _good_plan(), _row(1) + "\n" + '{"sha": "x"}' + "\n" + _row(2) + "\n")
    err = _error(tmp_path, capsys)
    assert err.startswith(f"forge: {shard / 'backtest.jsonl'}:2: not a backtest row: ")
    assert "Field required" in err


def test_a_row_that_is_not_utf8(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    shard = _shard(tmp_path, _good_plan(), (_row(1) + "\n").encode() + b"\xff\xfe\n")
    assert _error(tmp_path, capsys) == f"forge: {shard / 'backtest.jsonl'}:2: not UTF-8 text\n"


def test_a_cut_off_row_names_its_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rows = _row(1) + "\n" + _row(2)[:30] + "\n" + _row(3) + "\n"
    shard = _shard(tmp_path, _good_plan(), rows)
    err = _error(tmp_path, capsys)
    assert err.startswith(f"forge: {shard / 'backtest.jsonl'}:2: not a backtest row: ")
    assert "Invalid JSON" in err


def test_the_library_raises_a_value_error_naming_the_file(tmp_path: Path) -> None:
    shard = _shard(tmp_path, json.dumps({"picks": []}))
    with pytest.raises(proof.CoverageInputError, match="missing field") as info:
        proof.coverage(tmp_path)
    assert isinstance(info.value, ValueError)
    assert str(shard / "plan.json") in str(info.value)


def test_good_shards_and_gaps_still_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _shard(tmp_path, _good_plan(picks=3), _row(1) + "\n" + _row(2) + "\n")
    gap = tmp_path / "s1"
    gap.mkdir()
    (gap / "plan.json").write_text(json.dumps({"repo": "b/two", "picks": [{}]}))
    (tmp_path / "empty").mkdir()  # a folder with no plan is not a shard
    assert cli.main(["proof-coverage", str(tmp_path)]) == 0
    out, err = capsys.readouterr()
    assert "| a/one | 3 | 2 | no |" in out
    assert "| b/two | 1 | 0 | no |" in out
    assert err == ""
