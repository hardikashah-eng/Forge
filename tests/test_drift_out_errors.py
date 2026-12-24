"""detect-drift --out that can't be written: one line and exit 2, never a traceback.

A traceback exits 1, which a scheduled ``--fail-on-drift`` job reads as "drift found".
"""

from pathlib import Path

import pytest

from forge import cli
from tests.test_drift import _reviewed
from tests.test_profiling import repo  # noqa: F401 - a fixture

__all__ = ["repo"]


def _run(repo: Path, out: Path, *extra: str) -> int:  # noqa: F811
    return cli.main(["detect-drift", "--repo", str(repo), "--out", str(out), *extra])


def test_out_under_a_file_is_a_usage_error_not_drift(
    repo: Path,  # noqa: F811
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _reviewed(repo)
    live = repo / ".forge" / "risk-profile.yaml"
    before = live.read_text()
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x\n")
    capsys.readouterr()
    assert _run(repo, blocker / "proposal.yaml", "--fail-on-drift") == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and err[0].startswith("forge: ") and str(blocker) in err[0]
    assert "Traceback" not in err[0]
    assert blocker.read_text() == "x\n" and live.read_text() == before


def test_out_that_is_a_directory_is_a_usage_error(
    repo: Path,  # noqa: F811
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _reviewed(repo)
    target = tmp_path / "a-dir"
    target.mkdir()
    capsys.readouterr()
    assert _run(repo, target) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and err[0].startswith("forge: ") and str(target) in err[0]
    assert list(target.iterdir()) == []


def test_a_writable_out_still_gets_the_proposal(
    repo: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    _reviewed(repo)
    out = tmp_path / "new" / "drift.yaml"
    assert _run(repo, out, "--fail-on-drift") == 1  # drift found, proposal written
    assert "drift_from:" in out.read_text()
