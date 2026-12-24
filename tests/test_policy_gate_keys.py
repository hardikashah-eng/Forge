"""Policy and custom-dimension gates either act as written or are refused, never ignored."""

from pathlib import Path
from typing import Any

import pytest

from forge import custom_dimensions, scorecard
from forge.policy import Policy
from tests.test_compliance import _commit, _repo
from tests.test_custom_dimensions import PRIVACY

SAFE: dict[str, str | None] = {
    "src/pkg/__init__.py": "",
    "src/pkg/mod.py": "def calc(x: int) -> int:\n    return x\n",
}
SAFE_CHANGE: dict[str, str | None] = {
    "src/pkg/mod.py": "def calc(x: int) -> int:\n    return x + 1\n",
}


def _card(tmp_path: Path, policy: str, extra: dict[str, str | None] | None = None,
          only: list[str] | None = None) -> scorecard.Scorecard:  # fmt: skip
    tmp_path.mkdir(exist_ok=True)
    repo = _repo(tmp_path)
    base = _commit(repo, SAFE | {".forge/policy.yaml": policy} | (extra or {}), "base")
    head = _commit(repo, SAFE_CHANGE, "head")
    return scorecard.score(repo, base, head, only=only)


@pytest.mark.parametrize(
    ("gates", "message"),
    [
        ({"review_abov": 30}, "unknown gate 'review_abov'"),
        ({"review_if_increase_pct": 20}, "unknown gate 'review_if_increase_pct'"),
        ({"review_above": 59.5}, "isn't a whole number"),
        ({"review_above": "high"}, "isn't a whole number"),
        ({"block_above": True}, "isn't a whole number"),
    ],
)
def test_policy_refuses_gates_that_would_do_nothing(gates: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        Policy.model_validate({"dimensions": {"risk": {"gates": gates}}})


def test_policy_accepts_every_gate_it_reads() -> None:
    gates = {"review_above": 30, "block_above": "85", "review_below": 60.0, "block_below": None}
    policy = Policy.model_validate({"dimensions": {"risk": {"gates": gates}}})
    assert policy.dimensions["risk"].gates == gates  # unchanged, so fingerprints don't move


def test_a_policy_gate_for_the_other_direction_fails_closed(tmp_path: Path) -> None:
    # Breaks is lower-is-better: it reads *_above, so review_below used to do nothing.
    policy = "dimensions:\n  breaks:\n    gates:\n      review_below: 50\n"
    d = _card(tmp_path, policy, only=["breaks"]).dimension("breaks")
    assert d is not None and d.score == 0
    assert d.gate == "block"  # on_check_error
    assert any("review_below don't apply to Breaks" in r for r in d.reasons)
    assert any("review_above and block_above" in i for i in d.incomplete)


def test_the_wrong_direction_follows_on_check_error(tmp_path: Path) -> None:
    policy = ("gate:\n  on_check_error: review\n"
              "dimensions:\n  breaks:\n    gates:\n      block_below: 50\n")  # fmt: skip
    d = _card(tmp_path, policy, only=["breaks"]).dimension("breaks")
    assert d is not None and d.gate == "review"


def test_a_policy_gate_the_right_way_still_applies(tmp_path: Path) -> None:
    policy = "dimensions:\n  breaks:\n    gates:\n      review_above: -1\n"
    d = _card(tmp_path, policy, only=["breaks"]).dimension("breaks")
    assert d is not None and d.gate == "review" and d.incomplete == []
    assert "score 0 is above -1" in d.reasons


def test_policy_gates_apply_to_custom_dimensions(tmp_path: Path) -> None:
    files: dict[str, str | None] = {".forge/dimensions/privacy.yaml": PRIVACY}
    plain = _card(tmp_path / "a", "version: 1\n", files).dimension("privacy")
    assert plain is not None and plain.score == 100 and plain.gate == "pass"
    policy = "dimensions:\n  privacy:\n    gates:\n      review_below: 101\n"
    tightened = _card(tmp_path / "b", policy, files).dimension("privacy")
    assert tightened is not None and tightened.gate == "review"
    assert "score 100 is below 101" in tightened.reasons
    policy = "dimensions:\n  privacy:\n    gates:\n      review_above: 5\n"
    wrong_way = _card(tmp_path / "c", policy, files).dimension("privacy")
    assert wrong_way is not None and wrong_way.gate == "block"


@pytest.mark.parametrize(
    ("gates", "message"),
    [
        ("  review_belw: 100\n", "unknown gate 'review_belw'"),
        ("  review_above: 5\n", "gate review_above doesn't apply"),
        ("  review_below: 99.5\n", "isn't a whole number"),
    ],
)
def test_a_custom_dimension_file_with_dead_gates_fails_closed(
    tmp_path: Path, gates: str, message: str
) -> None:
    broken = PRIVACY.replace("  review_below: 100\n", gates)
    card = _card(tmp_path, "version: 1\n", {".forge/dimensions/privacy.yaml": broken})
    assert card.dimension("privacy") is None
    problem = card.dimension("custom_dimensions")
    assert problem is not None and problem.gate == "block"
    assert any(message in i and "privacy.yaml" in i for i in problem.incomplete)


def test_load_names_the_field_that_failed(tmp_path: Path) -> None:
    (tmp_path / custom_dimensions.DIRECTORY).mkdir(parents=True)
    (tmp_path / custom_dimensions.DIRECTORY / "x.yaml").write_text("id: x\ntitle: x\n")
    _, problems = custom_dimensions.load(tmp_path)
    assert problems == [".forge/dimensions/x.yaml: scoring: Field required"]
