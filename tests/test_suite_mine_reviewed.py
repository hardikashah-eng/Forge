"""``forge suite-mine --reviewed``: a bad reviewed-PR file is a clear error, not a traceback."""

import json
from pathlib import Path

import pytest

from forge import cli, suite_mine


def _file(tmp_path: Path, *rows: str) -> Path:
    path = tmp_path / "reviewed.jsonl"
    path.write_text("".join(row + "\n" for row in rows), encoding="utf-8")
    return path


def test_reads_numbers_and_strings_and_skips_blank_lines(tmp_path: Path) -> None:
    rows = [{"pr": 4}, {"pr": "#9"}, {"pr": "12"}, {"pr": " #15 ", "by": "someone"}]
    path = _file(tmp_path, json.dumps(rows[0]), "", *(json.dumps(row) for row in rows[1:]))

    assert suite_mine.load_reviewed(path) == {"#4", "#9", "#12", "#15"}


@pytest.mark.parametrize(
    ("row", "says"),
    [
        ("[2]", "expected an object"),
        ('"7"', "expected an object"),
        ("null", "expected an object"),
        ('{"number": 7}', "expected an object"),
        ("{not json", "not valid JSON"),
    ],
)
def test_a_row_that_is_not_an_object_with_pr_names_its_line(
    tmp_path: Path, row: str, says: str
) -> None:
    path = _file(tmp_path, json.dumps({"pr": 1}), "", row)

    with pytest.raises(suite_mine.ReviewedFileError) as caught:
        suite_mine.load_reviewed(path)

    assert str(caught.value).startswith(f"{path}:3: {says}")


@pytest.mark.parametrize("value", [None, True, 12.5, "", "#", "abc", "#12a", -3, [1], {"n": 1}])
def test_a_pr_value_that_is_not_a_number_is_rejected_not_kept_as_garbage(
    tmp_path: Path, value: object
) -> None:
    path = _file(tmp_path, json.dumps({"pr": value}))

    with pytest.raises(suite_mine.ReviewedFileError, match=r":1: \"pr\" must be a PR number"):
        suite_mine.load_reviewed(path)


def test_an_unreadable_file_is_the_same_error(tmp_path: Path) -> None:
    missing = tmp_path / "missing.jsonl"
    with pytest.raises(suite_mine.ReviewedFileError, match="cannot read the reviewed-PR list"):
        suite_mine.load_reviewed(missing)

    latin = tmp_path / "latin.jsonl"
    latin.write_bytes(b'{"pr": "\xe9"}\n')
    with pytest.raises(suite_mine.ReviewedFileError, match="cannot read the reviewed-PR list"):
        suite_mine.load_reviewed(latin)


def test_the_error_is_a_value_error(tmp_path: Path) -> None:
    assert issubclass(suite_mine.ReviewedFileError, ValueError)


@pytest.mark.parametrize("row", ["[2]", '{"number": 7}', '{"pr": null}'])
def test_command_exits_2_with_the_message_before_mining(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], row: str
) -> None:
    path = _file(tmp_path, row)
    out = tmp_path / "out"
    # The repo doesn't exist: the bad file must stop the command before any mining starts.
    args = ["suite-mine", str(tmp_path / "no-repo"), "--name", "x", "--out", str(out),
            "--reviewed", str(path)]  # fmt: skip

    assert cli.main(args) == 2
    err = capsys.readouterr().err
    assert err.startswith(f"forge: {path}:1: ")
    assert "Traceback" not in err
    assert not out.exists()
