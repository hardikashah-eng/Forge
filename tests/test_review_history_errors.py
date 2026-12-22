"""A malformed review-history file is a clear error naming the file and line, not a traceback."""

from pathlib import Path

import pytest

from forge import cli, review_history

GOOD = '{"sha": "%s", "pr": 1, "changes_requested": false, "review_rounds": 1}' % ("a" * 40)


def _write(tmp_path: Path, *lines: str) -> Path:
    path = tmp_path / "reviews.jsonl"
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("bad", "detail"),
    [
        ('{"sha": "b"', "Expecting"),  # cut-off JSON
        ("[2]", "valid dictionary"),  # valid JSON, not an object
        ('{"sha": "b", "pr": 2, "changes_requested": true}', "review_rounds: Field required"),
        ('{"sha": "b", "pr": "x", "changes_requested": true, "review_rounds": 1}', "pr: "),
    ],
)
def test_a_bad_row_names_the_file_the_line_and_the_problem(
    tmp_path: Path, bad: str, detail: str
) -> None:
    path = _write(tmp_path, GOOD, "", bad)  # the blank line still counts: the bad row is line 3

    with pytest.raises(review_history.ReviewHistoryError) as caught:
        review_history.load(path)

    message = str(caught.value)
    assert message.startswith(f"{path}:3: not a review-history row (")
    assert detail in message
    assert "\n" not in message  # one line, not pydantic's multi-line report


def test_the_error_is_still_a_value_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        review_history.load(_write(tmp_path, "[2]"))


def test_a_missing_file_names_the_file(tmp_path: Path) -> None:
    path = tmp_path / "absent.jsonl"
    with pytest.raises(review_history.ReviewHistoryError, match="cannot read the review history"):
        review_history.load_optional(path)


def test_good_rows_and_blank_lines_still_load(tmp_path: Path) -> None:
    loaded = review_history.load(_write(tmp_path, "", GOOD, "  "))
    assert list(loaded) == ["a" * 40] and loaded["a" * 40].pr == 1


@pytest.mark.parametrize("command", [["outcomes", "--no-szz"], ["replay", "--no-szz"]])
def test_commands_exit_2_with_the_message(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: list[str]
) -> None:
    path = _write(tmp_path, GOOD, '{"sha": "b", "pr": 2}')
    name, *rest = command
    argv = [name, str(tmp_path), *rest, "--review-history", str(path)]
    if name == "replay":
        argv += ["--out", str(tmp_path / "out")]

    assert cli.main(argv) == 2

    err = capsys.readouterr().err
    assert f"forge: {path}:2: not a review-history row (" in err
    assert "Traceback" not in err
