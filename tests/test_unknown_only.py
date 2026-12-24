"""``--only`` naming a dimension that doesn't exist fails closed instead of passing."""

from pathlib import Path

import pytest

from forge import cli, scorecard
from tests.test_compliance import _commit, _repo
from tests.test_custom_dimensions import PRIVACY

BASE = "def f(x):\n    return x\n"
HEAD = "def f(x):\n    if x:\n        return x\n    return 0\n"


def _pr(tmp_path: Path, policy: dict[str, str] | None = None) -> tuple[Path, str, str]:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/a.py": BASE, **(policy or {})}, "base")
    head = _commit(repo, {"src/a.py": HEAD}, "head")
    return repo, base, head


def test_a_misspelled_dimension_blocks_instead_of_passing(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path)
    card = scorecard.score(repo, base, head, only=["complexty"])
    assert card.gate == "block"
    refused = card.dimension("unknown_dimensions")
    assert refused is not None and refused.score is None
    assert refused.incomplete == ["unknown dimension 'complexty'"]
    assert "complexty" in refused.reasons[0] and "complexity" in refused.reasons[0]


def test_known_dimensions_still_score_beside_an_unknown_one(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path)
    card = scorecard.score(repo, base, head, only=["complexity", "nope", "also-nope"])
    assert [d.id for d in card.dimensions] == ["complexity", "unknown_dimensions"]
    refused = card.dimension("unknown_dimensions")
    assert refused is not None
    assert refused.incomplete == ["unknown dimension 'also-nope'", "unknown dimension 'nope'"]


def test_valid_only_lists_are_unchanged(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path)
    card = scorecard.score(repo, base, head, only=["complexity"])
    assert [d.id for d in card.dimensions] == ["complexity"]
    full = scorecard.score(repo, base, head)
    assert full.dimension("unknown_dimensions") is None


def test_a_custom_dimension_in_the_policy_is_known(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path, {".forge/dimensions/privacy.yaml": PRIVACY})
    card = scorecard.score(repo, base, head, only=["privacy"])
    assert [d.id for d in card.dimensions] == ["privacy"]


def test_a_dimension_the_policy_turns_off_is_known_not_refused(tmp_path: Path) -> None:
    policy = {".forge/policy.yaml": "dimensions:\n  complexity:\n    enabled: false\n"}
    repo, base, head = _pr(tmp_path, policy)
    card = scorecard.score(repo, base, head, only=["complexity"])
    assert card.dimensions == [] and card.gate == "pass"


def test_the_refusal_follows_on_check_error(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path, {".forge/policy.yaml": "gate:\n  on_check_error: review\n"})
    assert scorecard.score(repo, base, head, only=["complexty"]).gate == "review"


def test_forge_score_exits_non_zero_on_a_misspelled_dimension(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base, head = _pr(tmp_path)
    argv = ["score", "--repo", str(repo), "--base", base, "--head", head, "--only", "complexty"]
    assert cli.main(argv) == 1
    assert "Unknown dimensions" in capsys.readouterr().out


def test_mcp_score_pr_refuses_a_misspelled_dimension(tmp_path: Path) -> None:
    pytest.importorskip("mcp")
    from forge import mcp_server

    repo, base, head = _pr(tmp_path)
    out = mcp_server.score_pr(str(repo), base, head, only=["complexty"])
    assert out["scorecard"]["gate"] == "block"
