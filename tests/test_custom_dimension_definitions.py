"""A custom dimension's definition is its file in the policy revision, not a locked spec:
the scorecard says where it lives, explain_score returns it, and change sets aggregate it."""

from pathlib import Path

import pytest

from forge import changeset, report, scorecard
from forge.spec import SpecError
from tests.test_compliance import _commit
from tests.test_custom_dimensions import PRIVACY, _base

LOGGED: dict[str, str | None] = {"src/ui/u.py": "y = 2\nlog.info(user.email)\n"}


def _scored(tmp_path: Path) -> tuple[Path, scorecard.Scorecard]:
    repo, base = _base(tmp_path)
    return repo, scorecard.score(repo, base, _commit(repo, LOGGED, "log"))


def test_footer_names_the_dimension_file_not_a_locked_spec(tmp_path: Path) -> None:
    _, card = _scored(tmp_path)
    privacy, scope = card.dimension("privacy"), card.dimension("scope")
    assert privacy is not None and scope is not None
    footer = report.explain_markdown(privacy).strip().splitlines()[-1]
    assert "`.forge/dimensions/privacy.yaml`" in footer and "policy revision" in footer
    assert "spec/.forge" not in footer and "locked" not in footer
    built_in = report.explain_markdown(scope).strip().splitlines()[-1]
    assert built_in.startswith("<sub>Formula: `spec/scoring/scope.v") and "locked" in built_in
    assert "spec/.forge" not in report.scorecard_markdown(card)


def test_is_custom() -> None:
    assert scorecard.is_custom(".forge/dimensions/privacy.yaml")
    assert not scorecard.is_custom("scoring/risk.v2.md")
    assert not scorecard.is_custom(".forge/policy.yaml")


def test_definition_is_the_file_that_scored_it(tmp_path: Path) -> None:
    repo, card = _scored(tmp_path)
    privacy = card.dimension("privacy")
    assert privacy is not None
    assert scorecard.definition(repo, card.policy_revision, privacy) == PRIVACY
    changed = privacy.model_copy(update={"spec_sha256": "0" * 64})
    with pytest.raises(SpecError, match="isn't the file that scored privacy"):
        scorecard.definition(repo, card.policy_revision, changed)
    scope = card.dimension("scope")
    assert scope is not None
    assert scorecard.definition(repo, card.policy_revision, scope).startswith("---\nid: scope\n")


def test_explain_score_returns_a_custom_dimensions_file(tmp_path: Path) -> None:
    pytest.importorskip("mcp")
    from forge import mcp_server

    repo, base = _base(tmp_path)
    head = _commit(repo, LOGGED, "log")
    out = mcp_server.explain_score(str(repo), "privacy", base, head, include_formula=True)
    assert out["formula"] == PRIVACY
    assert out["result"]["score"] == 70


def _member(tmp_path: Path, name: str, privacy: str = PRIVACY) -> changeset.Member:
    (tmp_path / name).mkdir()
    repo, base = _base(tmp_path / name, {".forge/dimensions/privacy.yaml": privacy})
    head = _commit(repo, LOGGED, "log")
    return changeset.Member(name=name, repo=repo, base=base, head=head)


def test_change_set_aggregates_a_custom_dimension(tmp_path: Path) -> None:
    summed = PRIVACY + "aggregate: sum\n"
    members = [_member(tmp_path, "api", summed), _member(tmp_path, "web", summed)]

    cs = changeset.score_changeset(changeset.Manifest(link="JIRA-7", members=members))

    privacy = next(d for d in cs.dimensions if d.id == "privacy")
    assert privacy.method == "sum"  # the file's own aggregate, not the default
    assert privacy.member_scores == {"api": 70, "web": 70}
    assert privacy.score == 100 and privacy.gate == "review"  # its review_below: 100
    assert not any("define it differently" in r for r in privacy.reasons)


def test_change_set_says_when_members_define_it_differently(tmp_path: Path) -> None:
    other = PRIVACY.replace("points: 30", "points: 40")
    members = [_member(tmp_path, "api"), _member(tmp_path, "web", other)]

    cs = changeset.score_changeset(changeset.Manifest(link="JIRA-8", members=members))

    privacy = next(d for d in cs.dimensions if d.id == "privacy")
    assert privacy.method == "min" and privacy.member_scores == {"api": 70, "web": 60}
    assert privacy.score == 60
    assert "members define it differently; aggregated with api's definition" in privacy.reasons
