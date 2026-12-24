"""`forge spec verify` treats a revision that doesn't resolve as an input error."""

from pathlib import Path

import pytest

from forge import cli, spec
from tests.test_compliance import _commit, _repo


def _two_specs(tmp_path: Path) -> tuple[Path, str]:
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {"spec/scoring/x.v1.md": "---\nid: x\n---\nv1\n", "spec/scoring/y.v1.md": "y\n"},
        "base",
    )
    return repo, base


def test_unresolvable_head_is_an_input_error_not_deleted_specs(tmp_path: Path) -> None:
    repo, base = _two_specs(tmp_path)
    with pytest.raises(spec.SpecError, match="head revision 'refs/forge/no-such-head' does not"):
        spec.verify_immutable(repo, base, "refs/forge/no-such-head")


def test_unresolvable_base_is_an_input_error(tmp_path: Path) -> None:
    repo, _ = _two_specs(tmp_path)
    with pytest.raises(spec.SpecError, match="base revision 'origin/no-such-base' does not"):
        spec.verify_immutable(repo, "origin/no-such-base", "HEAD")


def test_cli_exits_2_on_a_typo_d_head_and_names_no_spec(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base = _two_specs(tmp_path)
    code = cli.main(["spec", "verify", "--repo", str(repo), "--base", base, "--head", "HAED"])
    out = capsys.readouterr()
    assert code == 2
    assert "does not resolve" in out.err
    assert "was deleted" not in out.err
    assert "locked scoring specs were changed" not in out.err


def test_cli_still_trips_on_a_real_deletion(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base = _two_specs(tmp_path)
    head = _commit(repo, {"spec/scoring/y.v1.md": None}, "delete")
    code = cli.main(["spec", "verify", "--repo", str(repo), "--base", base, "--head", head])
    assert code == 1
    assert "spec/scoring/y.v1.md was deleted" in capsys.readouterr().err


def test_a_tree_still_counts_as_a_revision(tmp_path: Path) -> None:
    repo, base = _two_specs(tmp_path)
    tree = spec._git(repo, "rev-parse", f"{base}^{{tree}}").stdout.strip()
    assert spec.verify_immutable(repo, base, tree) == []
