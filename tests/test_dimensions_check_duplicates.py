"""``forge dimensions check`` reports two dimension files that share one id."""

from pathlib import Path

import pytest

from forge import cli

PENALTY = """\
id: {id}
title: {title}
status: {status}
scoring:
  method: penalty
  signals:
    - id: hits
      collector: pattern
      params: {{ pattern: "{pattern}", points: 30 }}
"""


def _write(repo: Path, name: str, dimension_id: str, status: str = "active") -> None:
    folder = repo / ".forge" / "dimensions"
    folder.mkdir(parents=True, exist_ok=True)
    text = PENALTY.format(id=dimension_id, title=name, status=status, pattern=name)
    (folder / f"{name}.yaml").write_text(text)


def _check(repo: Path) -> int:
    return cli.main(["dimensions", "check", "--repo", str(repo)])


def test_two_files_with_one_id_fail(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(tmp_path, "a", "privacy")
    _write(tmp_path, "b", "privacy")
    assert _check(tmp_path) == 1
    out, err = capsys.readouterr()
    assert "a.yaml: privacy v1 (active)" in out and "b.yaml: privacy v1 (active)" in out
    assert (
        "forge: .forge/dimensions/a.yaml, .forge/dimensions/b.yaml: "
        "id 'privacy' is defined by 2 files"
    ) in err


def test_duplicate_counts_files_that_are_not_active(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(tmp_path, "a", "privacy")
    _write(tmp_path, "b", "privacy", status="proposed")
    assert _check(tmp_path) == 1
    assert "id 'privacy' is defined by 2 files" in capsys.readouterr().err


def test_one_line_per_id(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for name in ("a", "b", "c"):
        _write(tmp_path, name, "privacy")
    _write(tmp_path, "d", "export")
    _write(tmp_path, "e", "export")
    assert _check(tmp_path) == 1
    err = capsys.readouterr().err.splitlines()
    assert err == [
        "forge: .forge/dimensions/d.yaml, .forge/dimensions/e.yaml: "
        "id 'export' is defined by 2 files",
        "forge: .forge/dimensions/a.yaml, .forge/dimensions/b.yaml, .forge/dimensions/c.yaml: "
        "id 'privacy' is defined by 3 files",
    ]


def test_distinct_ids_still_pass(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(tmp_path, "a", "privacy")
    _write(tmp_path, "b", "export")
    assert _check(tmp_path) == 0
    assert capsys.readouterr().err == ""
