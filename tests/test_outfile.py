"""Output files of the long-running commands: a missing directory is created, and a path
that can't be written is refused before the run starts, never with a traceback after it."""

import os
from pathlib import Path
from typing import Any, NoReturn

import pytest

from forge import cli, covmap, fluffgroups, mutation, outfile
from tests.test_compliance import _commit, _repo
from tests.test_coverage_map import GRADE as MAPPED
from tests.test_coverage_map import GRADE_TEST as MAPPED_TEST
from tests.test_fluff_groups import _pr as _fluff_pr
from tests.test_mutation import _pr as _mutation_pr


def _never(*_args: Any, **_kwargs: Any) -> NoReturn:
    raise AssertionError("the run started although its output can't be written")


# ── outfile.check and outfile.write ─────────────────────────────────────────────────


def test_check_creates_the_missing_directory(tmp_path: Path) -> None:
    out = tmp_path / "evidence" / "nested" / "map.json"
    assert outfile.check(out) is None
    assert out.parent.is_dir()
    assert not out.exists()  # nothing is written until the result is ready


def test_check_accepts_an_existing_file(tmp_path: Path) -> None:
    out = tmp_path / "old.json"
    out.write_text("{}")
    assert outfile.check(out) is None
    assert out.read_text() == "{}"


def test_check_refuses_a_directory(tmp_path: Path) -> None:
    problem = outfile.check(tmp_path)
    assert problem is not None and "is a directory" in problem


def test_check_refuses_a_path_under_a_file(tmp_path: Path) -> None:
    blocker = tmp_path / "evidence"
    blocker.write_text("not a directory")
    problem = outfile.check(blocker / "map.json")
    assert problem is not None and "can't create its directory" in problem
    assert blocker.read_text() == "not a directory"


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
def test_check_refuses_a_read_only_directory(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        problem = outfile.check(locked / "map.json")
    finally:
        locked.chmod(0o700)
    assert problem is not None and "isn't writable" in problem


def test_write_reports_a_failure_instead_of_raising(tmp_path: Path) -> None:
    problem = outfile.write(tmp_path / "gone" / "map.json", "{}")
    assert problem is not None and "can't write it" in problem
    assert outfile.write(tmp_path / "map.json", "{}") is None
    assert (tmp_path / "map.json").read_text(encoding="utf-8") == "{}"


# ── the commands ────────────────────────────────────────────────────────────────────


def test_fluff_groups_json_goes_into_a_new_directory(tmp_path: Path) -> None:
    repo, base, head = _fluff_pr(tmp_path)
    out = tmp_path / "evidence" / "groups.json"
    code = cli.main(["fluff-groups", "--repo", str(repo), "--base", base, "--head", head,
                     "--json", str(out)])  # fmt: skip
    assert code == 0
    assert fluffgroups.load(out).groups


def test_fluff_groups_refuses_a_directory_before_grouping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base, head = _fluff_pr(tmp_path)
    monkeypatch.setattr(fluffgroups, "collect", _never)
    code = cli.main(["fluff-groups", "--repo", str(repo), "--base", base, "--head", head,
                     "--json", str(tmp_path)])  # fmt: skip
    assert code == 2
    assert "--json" in capsys.readouterr().err


def test_coverage_map_goes_into_a_new_directory(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": "x = 1\n"}, "base")
    head = _commit(repo, {"lib.py": MAPPED, "tests/test_grade.py": MAPPED_TEST}, "head")
    out = tmp_path / "evidence" / "coverage-map.json"
    code = cli.main(["coverage-map", "--repo", str(repo), "--base", base, "--head", head,
                     "--out", str(out), "--allow-exec"])  # fmt: skip
    assert code == 0
    assert covmap.load(out).status == "measured"


def test_coverage_map_refuses_a_path_under_a_file_before_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base, head = _fluff_pr(tmp_path)
    (tmp_path / "evidence").write_text("a file")
    monkeypatch.setattr(covmap, "collect", _never)
    code = cli.main(["coverage-map", "--repo", str(repo), "--base", base, "--head", head,
                     "--out", str(tmp_path / "evidence" / "map.json"), "--allow-exec"])  # fmt: skip
    assert code == 2
    assert "--out" in capsys.readouterr().err


def test_mutate_goes_into_a_new_directory(tmp_path: Path) -> None:
    repo, base, head = _mutation_pr(tmp_path, {"main.go": "package main\n"})
    out = tmp_path / "evidence" / "mutation.json"
    code = cli.main(["mutate", "--repo", str(repo), "--base", base, "--head", head,
                     "--out", str(out), "--allow-exec"])  # fmt: skip
    assert code == 0
    assert mutation.load(out).not_measured == ["main.go"]


def test_mutate_refuses_a_directory_before_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base, head = _mutation_pr(tmp_path, {"main.go": "package main\n"})
    monkeypatch.setattr(mutation, "collect", _never)
    code = cli.main(["mutate", "--repo", str(repo), "--base", base, "--head", head,
                     "--out", str(tmp_path), "--allow-exec"])  # fmt: skip
    assert code == 2
    assert "is a directory" in capsys.readouterr().err
