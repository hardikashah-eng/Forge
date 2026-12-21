"""R1, sent back in review: fetching review history, labelling, and the proof report."""

import json
from pathlib import Path
from typing import Any

import pytest

from forge import cli, github, github_history, outcomes, proof, review_history
from forge.backtest import Row
from tests.test_outcomes import history  # noqa: F401 - pytest fixture
from tests.test_proof_report import _rows

AUTHOR = {"login": "dev", "type": "User"}
ALICE = {"login": "alice", "type": "User"}
BOT = {"login": "lint[bot]", "type": "Bot"}


def _pr(number: int, sha: str | None = "m" * 40) -> dict[str, Any]:
    return {"number": number, "merge_commit_sha": sha, "user": AUTHOR}


def _review(user: dict[str, str], state: str, commit: str) -> dict[str, Any]:
    return {"user": user, "state": state, "commit_id": commit}


def test_rounds_and_changes_requested_ignore_the_author_and_bots() -> None:
    reviews = [
        _review(AUTHOR, "COMMENTED", "a"), _review(BOT, "CHANGES_REQUESTED", "a"),
        _review(ALICE, "COMMENTED", "a"), _review(AUTHOR, "COMMENTED", "b"),
    ]  # fmt: skip
    record = review_history.reduce(_pr(1), reviews)
    assert record is not None
    assert (record.changes_requested, record.review_rounds, record.sent_back) == (False, 1, False)

    again = review_history.reduce(_pr(2), [*reviews, _review(ALICE, "APPROVED", "b")])
    assert again is not None and again.review_rounds == 2 and again.sent_back

    asked = review_history.reduce(_pr(3), [_review(ALICE, "CHANGES_REQUESTED", "a")])
    assert asked is not None and asked.sent_back
    assert review_history.reduce(_pr(4, sha=None), reviews) is None


def test_fetch_and_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(github_history, "merged_prs", lambda *_: [_pr(7, "c" * 40)])
    monkeypatch.setattr(github, "reviews",
                        lambda *_: [_review(ALICE, "CHANGES_REQUESTED", "x")])  # fmt: skip
    records = review_history.fetch_github("token", "o/r")
    review_history.save(records, tmp_path / "r.jsonl")

    loaded = review_history.load(tmp_path / "r.jsonl")

    assert loaded["c" * 40].pr == 7 and loaded["c" * 40].changes_requested


def test_command_needs_a_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("FORGE_GITHUB_TOKEN", raising=False)
    assert cli.main(["review-history", "o/r"]) == 2


def test_r1_is_its_own_label_set(history: tuple[Path, dict[str, str]]) -> None:  # noqa: F811
    repo, s = history
    plain = {o.sha: o for o in outcomes.label(repo)}
    reviews = {
        s["docs"]: review_history.Review(sha=s["docs"], pr=3, changes_requested=True,
                                         review_rounds=1),
        s["cache"]: review_history.Review(sha=s["cache"], pr=4, changes_requested=False,
                                          review_rounds=1),
    }  # fmt: skip

    labelled = {o.sha: o for o in outcomes.label(repo, reviews=reviews)}

    docs = labelled[s["docs"]]
    assert docs.positive_review and not docs.positive and not docs.positive_any
    assert [lab.kind for lab in docs.labels] == ["changes-requested"]
    assert not labelled[s["cache"]].positive_review
    for sha, before in plain.items():  # every other label is unchanged
        assert [lab for lab in labelled[sha].labels if lab.level != "R1"] == before.labels


def test_outcomes_command_reads_review_history(
    history: tuple[Path, dict[str, str]],  # noqa: F811
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    repo, s = history
    path = tmp_path / "r.jsonl"
    review_history.save([review_history.Review(sha=s["docs"], pr=3, changes_requested=False,
                                               review_rounds=2)], path)  # fmt: skip

    assert cli.main(["outcomes", str(repo), "--no-szz", "--positives",
                     "--review-history", str(path)]) == 0  # fmt: skip

    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    docs = next(r for r in rows if r["sha"] == s["docs"])
    assert docs["labels"][0]["kind"] == "re-reviewed"


def test_proof_report_adds_a_review_section_only_with_review_labels(tmp_path: Path) -> None:
    rows = _rows("a/one")
    plain = proof.build(rows)
    assert plain.review_dimensions == []
    assert "sent back by a reviewer" not in proof.markdown(plain)

    reviewed = [r.model_copy(update={"positive_review": r.risk_by_dimension["noise"] > 60})
                for r in rows]  # fmt: skip
    result = proof.build(reviewed)

    assert [d.verdict for d in result.dimensions] == [d.verdict for d in plain.dimensions]
    by_id = {d.id: d for d in result.review_dimensions}
    assert by_id["noise"].auc is not None and by_id["noise"].auc > 0.9
    assert "sent back by a reviewer (R1)" in proof.markdown(result)
    proof.write(result, tmp_path)
    assert json.loads((tmp_path / "dimension-verdicts.json").read_text()) == {
        d.id: d.verdict for d in plain.dimensions
    }


def test_old_rows_load_without_the_review_field() -> None:
    line = _rows("a/one", n=1)[0].model_dump(mode="json")
    del line["positive_review"]
    assert Row.model_validate(line).positive_review is False
