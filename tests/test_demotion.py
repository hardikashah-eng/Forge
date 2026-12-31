"""Demotion: informational dimensions are scored and shown but never gate."""

import json
from pathlib import Path

import pytest
import yaml

from forge import changeset, cli, demotion, report, scorecard
from forge.dimensions.breaks import Breaks
from forge.policy import DimensionPolicy, Policy
from tests.test_compliance import _commit, _repo

BEFORE: dict[str, str | None] = {
    "src/pkg/__init__.py": "",
    "src/pkg/mod.py": "def calc(x: int) -> int:\n    return x\n",
    "src/pkg/use.py": "from pkg.mod import calc\n\nTOTAL: int = calc(1)\n",
}
AFTER: dict[str, str | None] = {"src/pkg/mod.py": "def other(x: int) -> int:\n    return x\n"}
DEMOTED = "dimensions:\n  breaks:\n    informational: true\n"


def _change(tmp_path: Path, policy: str = "", head_policy: str = "") -> tuple[Path, str, str]:
    """A PR that removes a function its repo still calls, which Breaks blocks."""
    tmp_path.mkdir(exist_ok=True)
    repo = _repo(tmp_path)
    base = _commit(repo, BEFORE | ({".forge/policy.yaml": policy} if policy else {}), "base")
    head = _commit(
        repo, AFTER | ({".forge/policy.yaml": head_policy} if head_policy else {}), "head"
    )
    return repo, base, head


def test_a_demoted_dimension_keeps_its_score_but_never_gates(tmp_path: Path) -> None:
    gating = scorecard.score(*_change(tmp_path / "a"), only=["breaks"])
    shown = scorecard.score(*_change(tmp_path / "b", DEMOTED), only=["breaks"])
    before, after = gating.dimensions[0], shown.dimensions[0]

    assert gating.gate == "block"
    assert shown.gate == after.gate == "pass"
    assert (after.score, after.items) == (before.score, before.items)
    assert after.extra["undemoted_gate"] == "block"
    assert "doesn't gate (would be BLOCK)" in report.scorecard_markdown(shown)


def test_a_pr_cannot_demote_the_dimension_that_judges_it(tmp_path: Path) -> None:
    card = scorecard.score(*_change(tmp_path, head_policy=DEMOTED), only=["breaks"])
    assert card.gate == "block"


def test_a_tampered_spec_still_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Breaks, "spec_sha256", "0" * 64)
    card = scorecard.score(*_change(tmp_path, DEMOTED), only=["breaks"])
    assert card.gate == "block"


@pytest.mark.parametrize("dimension_id", ["compliance", "security"])
def test_evidence_dimensions_cannot_be_demoted(dimension_id: str) -> None:
    with pytest.raises(ValueError, match="can't be informational"):
        Policy.model_validate({"dimensions": {dimension_id: {"informational": True}}})


@pytest.mark.parametrize(("second", "expected"), [(DEMOTED, "pass"), ("", "block")])
def test_a_change_set_gates_unless_every_repo_demoted_it(
    tmp_path: Path, second: str, expected: str
) -> None:
    members = []
    for name, policy in (("api", DEMOTED), ("web", second)):
        repo, base, head = _change(tmp_path / name, policy)
        members.append(changeset.Member(name=name, repo=repo, base=base, head=head))

    result = changeset.score_changeset(changeset.Manifest(link="T-1", members=members))

    breaks = next(d for d in result.dimensions if d.id == "breaks")
    assert breaks.score
    assert breaks.gate == expected


def test_proposal_applies_verdicts_and_keeps_other_settings() -> None:
    policy = Policy(dimensions={
        "risk": DimensionPolicy(informational=True, gates={"review_above": 30}),
        "scope": DimensionPolicy(enabled=False),
    })  # fmt: skip
    verdicts = {"risk": "gating", "readability": "informational", "security": "informational"}

    block = yaml.safe_load(demotion.to_yaml(demotion.propose(verdicts, policy)))

    # Risk earned its gate back: it says so explicitly, since Forge demotes it by default.
    assert block == {"dimensions": {
        "readability": {"informational": True},
        "risk": {"gates": {"review_above": 30}, "informational": False},
        "scope": {"enabled": False},
    }}  # fmt: skip
    Policy.model_validate(block)


def test_command_prints_a_block_and_never_writes_the_policy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    verdicts = tmp_path / "dimension-verdicts.json"
    verdicts.write_text(json.dumps({"risk": "gating", "scope": "informational"}))

    assert cli.main(["propose-demotions", str(verdicts), "--repo", str(tmp_path)]) == 0

    out, err = capsys.readouterr()
    proposed = {"risk": {"informational": False}, "scope": {"informational": True}}
    assert yaml.safe_load(out) == {"dimensions": proposed}
    assert "risk restored" in err  # scope is already informational by default
    assert not (tmp_path / ".forge").exists()


@pytest.mark.parametrize("content", ["{}", "[]", "not json", '{"risk": "maybe"}'])
def test_command_refuses_a_file_that_is_not_verdicts(tmp_path: Path, content: str) -> None:
    verdicts = tmp_path / "v.json"
    verdicts.write_text(content)
    assert cli.main(["propose-demotions", str(verdicts), "--repo", str(tmp_path)]) == 2
