"""``forge calibrate`` and ``forge proof-report`` name the file and line of a bad input."""

import argparse
from pathlib import Path

import pytest
from pydantic import ValidationError

from forge import calibrate, cli, commands
from forge.backtest import Row
from forge.commands import backtest_rows


def _row(i: int) -> Row:
    return Row(
        sha=f"{i:012d}", pr=f"#{i}", title="", lines_changed=10, files_changed=1, churn=0,
        gate="pass", fingerprint="", risk_by_dimension={"risk": 10}, merged_at=i,
        positive=False, positive_any=False, repo="a/one",
    )  # fmt: skip


def _good(path: Path, n: int = 2) -> Path:
    path.write_text("".join(_row(i).model_dump_json() + "\n" for i in range(n)), encoding="utf-8")
    return path


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str]:
    code = cli.main(list(argv))
    return code, capsys.readouterr().err


@pytest.mark.parametrize("command", ["calibrate", "proof-report"])
def test_a_missing_file_exits_2_naming_it(
    command: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "gone.jsonl"
    code, err = _run(capsys, command, str(_good(tmp_path / "a.jsonl")), str(missing))
    assert code == 2
    assert err == f"forge: {missing}: cannot read the rows: No such file or directory\n"


@pytest.mark.parametrize("command", ["calibrate", "proof-report"])
def test_a_line_that_is_not_json_exits_2_with_file_and_line(
    command: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = _good(tmp_path / "a.jsonl")
    second = _good(tmp_path / "b.jsonl")
    with second.open("a", encoding="utf-8") as fh:
        fh.write("\nnot json\n")  # a blank line 3, then line 4
    code, err = _run(capsys, command, str(first), str(second), "--out", str(tmp_path / "o"))
    assert code == 2
    assert err.startswith(f"forge: {second}:4: not a backtest row: Invalid JSON")
    assert "interrupted" not in err
    assert not (tmp_path / "o").exists()


def test_a_row_missing_fields_names_the_first_field(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "rows.jsonl"
    path.write_text('{"sha": "abc", "pr": "#1"}\n', encoding="utf-8")
    code, err = _run(capsys, "proof-report", str(path))
    assert code == 2
    assert err.startswith(f"forge: {path}:1: not a backtest row: title: Field required (and ")


def test_a_file_that_is_not_utf8_names_the_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _good(tmp_path / "rows.jsonl")
    with path.open("ab") as fh:
        fh.write(b"\xff\xfe\n")
    code, err = _run(capsys, "calibrate", str(path))
    assert (code, err) == (2, f"forge: {path}:3: not UTF-8 text\n")


def test_a_directory_is_reported_as_unreadable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, err = _run(capsys, "proof-report", str(tmp_path))
    assert code == 2
    assert err.startswith(f"forge: {tmp_path}: cannot read the rows: ")


def test_a_partly_written_last_line_says_the_replay_may_have_stopped(tmp_path: Path) -> None:
    # Checked on the function: once #136 merges, the loaders skip such a line instead.
    path = _good(tmp_path / "rows.jsonl")
    with path.open("a", encoding="utf-8") as fh:
        fh.write(_row(9).model_dump_json()[:40])  # no newline: cut off mid-row
    found = backtest_rows.first_unreadable([path])
    assert found is not None
    assert found.startswith(f"{path}:3: not a backtest row: Invalid JSON")
    assert found.endswith("was the replay interrupted?)")


def test_an_error_that_is_not_about_the_inputs_is_raised_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: object) -> object:
        return Row.model_validate({})  # a ValidationError from the fit, not from a row

    monkeypatch.setattr(calibrate, "run", broken)
    path = tmp_path / "rows.jsonl"
    signals = {"risk": {"x": {"raw": 1.0}}}
    row = _row(1).model_copy(update={"signals": signals})
    path.write_text(row.model_dump_json() + "\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        cli.main(["calibrate", str(path), "--out", str(tmp_path / "o")])


def test_first_unreadable_is_none_for_good_files_and_skips_blank_lines(tmp_path: Path) -> None:
    path = _good(tmp_path / "rows.jsonl")
    with path.open("a", encoding="utf-8") as fh:
        fh.write("\n   \n")
    assert backtest_rows.first_unreadable([path, _good(tmp_path / "b.jsonl", n=0)]) is None


def test_first_unreadable_names_the_first_bad_input_in_order(tmp_path: Path) -> None:
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{}\n", encoding="utf-8")
    missing = tmp_path / "gone.jsonl"
    found = backtest_rows.first_unreadable([_good(tmp_path / "a.jsonl"), bad, missing])
    assert found is not None
    assert found.startswith(f"{bad}:1: not a backtest row: ")


def test_it_runs_before_the_commands_it_guards_and_ignores_the_rest() -> None:
    names = [m.__name__.rsplit(".", 1)[1] for m in commands.modules()]
    assert names.index("backtest_rows") < names.index("calibrate")
    assert names.index("backtest_rows") < names.index("proof")
    assert backtest_rows.run(argparse.Namespace(command="proof-coverage", root=Path("x"))) is None
