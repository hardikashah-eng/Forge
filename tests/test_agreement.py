"""forge agreement: recorded auto-approval decisions graded against reviewers and reverts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from forge import autoapprove, cli, github, github_history, outcomes
from forge.autoapprove import Decision
from forge.commands import agreement
from forge.outcomes import Label, Outcome

BOT = {"login": "github-actions[bot]", "type": "Bot"}
PERSON = {"login": "mallory", "type": "User"}


def _scorecard(
    qualifies: bool, mode: str = "dry_run", user: dict[str, Any] = BOT
) -> dict[str, Any]:
    note = autoapprove.markdown(Decision(qualifies, [] if qualifies else ["too big"], 0), mode)
    return {"body": github.with_marker(note + "scorecard"), "user": user}


def _pr(number: int, sha: str, author: str = "alice") -> dict[str, Any]:
    return {"number": number, "merge_commit_sha": sha, "merged_at": "2026-01-01T00:00:00Z",
            "user": {"login": author, "type": "User"}}  # fmt: skip


def _review(state: str, login: str = "bob", commit: str = "c1") -> dict[str, Any]:
    return {"state": state, "user": {"login": login, "type": "User"}, "commit_id": commit}


def _outcome(sha: str, *, reverted: bool = False, censored: bool = False) -> Outcome:
    labels = [Label(level="L1", kind="revert", by="f" * 12, by_title="Revert", days=2.0,
                    confidence="high")] if reverted else []  # fmt: skip
    return Outcome(sha=sha, pr="", title="t", merged_at=0, censored=censored, labels=labels)


# --- reading the decision


def test_the_decision_is_read_back_from_forges_own_scorecard() -> None:
    assert agreement.recorded_decision([_scorecard(True)]) == (True, "dry_run")
    assert agreement.recorded_decision([_scorecard(False, "approve")]) == (False, "approve")
    assert agreement.recorded_decision([{"body": "plain", "user": BOT}]) is None


def test_a_person_cannot_plant_a_decision() -> None:
    # someone pastes a scorecard with the marker and a "would approve" tag
    assert agreement.recorded_decision([_scorecard(True, user=PERSON)]) is None
    # unless the gate is known to post as that account
    assert agreement.recorded_decision([_scorecard(True, user=PERSON)], "mallory") == (
        True, "dry_run")  # fmt: skip
    # and then a bot comment doesn't count
    assert agreement.recorded_decision([_scorecard(True)], "mallory") is None


def test_a_quoted_or_fenced_tag_is_not_forges() -> None:
    tag = "<!-- forge-auto-approval qualifies=true mode=dry_run -->"
    below = "## Forge scorecard · ✅ PASS\n\n"  # the scorecard and anything the PR put in it
    for body in (f"> {tag}", f"text {tag}", f"{below}{tag}", f"{below}```\n{tag}\n```"):
        comment = {"body": github.with_marker(body), "user": BOT}
        assert agreement.recorded_decision([comment]) is None, body


def test_the_newest_scorecard_wins() -> None:
    assert agreement.recorded_decision([_scorecard(True), _scorecard(False)]) == (
        False, "dry_run")  # fmt: skip


def test_record_uses_people_reviews_only() -> None:
    pr = _pr(5, "a" * 40)
    reviews = [_review("CHANGES_REQUESTED", "alice"),  # the author
               _review("CHANGES_REQUESTED", "ci[bot]")]  # a bot  # fmt: skip
    got = agreement.record(pr, [_scorecard(True)], reviews)
    assert isinstance(got, agreement.Recorded) and not got.changes_requested
    got = agreement.record(pr, [_scorecard(True)], [_review("CHANGES_REQUESTED")])
    assert isinstance(got, agreement.Recorded) and got.changes_requested
    assert isinstance(agreement.record(pr, [], []), agreement.Skipped)
    assert isinstance(agreement.record(_pr(6, ""), [_scorecard(True)], []), agreement.Skipped)


# --- grading


def _records() -> list[agreement.Recorded]:
    def r(pr: int, qualified: bool, cr: bool) -> agreement.Recorded:
        return agreement.Recorded(pr=pr, sha=f"{pr:040d}", qualified=qualified, mode="dry_run",
                                  changes_requested=cr)  # fmt: skip

    return [r(1, True, False), r(2, True, False), r(3, True, True), r(4, False, False),
            r(5, False, True), r(6, False, False), r(7, True, False), r(8, True, True)]  # fmt: skip


def _ledger() -> dict[str, Outcome]:
    return {
        f"{1:040d}": _outcome(f"{1:040d}"),
        f"{2:040d}": _outcome(f"{2:040d}", reverted=True),
        f"{3:040d}": _outcome(f"{3:040d}"),
        f"{4:040d}": _outcome(f"{4:040d}"),
        f"{5:040d}": _outcome(f"{5:040d}"),
        f"{6:040d}": _outcome(f"{6:040d}", reverted=True),
        f"{7:040d}": _outcome(f"{7:040d}", censored=True),
        # 8 is not in the clone, but it was sent back, so it is graded anyway
    }


def test_fixture_history_gives_the_expected_grades() -> None:
    report = agreement.grade("o/r", _records(), _ledger())
    grades = {g["pr"]: g["grade"] for g in report.graded}
    assert grades == {1: "correct approval", 2: "wrong approval", 3: "wrong approval",
                      4: "unnecessary hold", 5: "correct hold", 6: "correct hold",
                      8: "wrong approval"}  # fmt: skip
    assert report.wrong_approvals == [2, 3, 8]
    assert [(s.pr, s.reason) for s in report.skipped] == [(7, "merged inside the outcome window")]
    s = report.summary
    assert (s["decisions"], s["correct approval"], s["wrong approval"]) == (7, 1, 3)
    assert (s["correct hold"], s["unnecessary hold"]) == (2, 1)
    assert s["agreement"] == round(3 / 7, 4)
    assert s["qualified_revert_rate"] == 0.25  # #2 of #1, #2, #3, #8


def test_an_unknown_outcome_is_skipped_not_counted_as_fine() -> None:
    rec = agreement.Recorded(pr=9, sha="9" * 40, qualified=True, mode="approve",
                             changes_requested=False)  # fmt: skip
    report = agreement.grade("o/r", [rec], {})
    assert report.graded == [] and report.summary["agreement"] is None
    assert report.skipped[0].reason == "merge commit not in the clone's history"


def test_the_same_history_gives_the_same_report_in_any_order() -> None:
    first = agreement.grade("o/r", _records(), _ledger())
    again = agreement.grade("o/r", list(reversed(_records())) + _records()[:2], _ledger())
    assert first.model_dump_json() == again.model_dump_json()
    assert agreement.markdown(first) == agreement.markdown(again)


def test_markdown_lists_every_wrong_approval() -> None:
    text = agreement.markdown(agreement.grade("o/r", _records(), _ledger()))
    assert "- #2: reverted or regression-linked" in text
    assert "- #3: changes requested" in text and "- #8: changes requested" in text
    assert "agreement 42.9%" in text and "1 PR(s): merged inside the outcome window" in text


# --- the history file


def test_history_round_trips_and_bad_rows_name_their_line(tmp_path: Path) -> None:
    path = tmp_path / "h.jsonl"
    path.write_text(agreement.dumps(list(reversed(_records()))), encoding="utf-8")
    assert agreement.load(path) == _records()
    path.write_text(path.read_text(encoding="utf-8") + '{"pr": "x"}\n', encoding="utf-8")
    with pytest.raises(agreement.AgreementError, match=r"h\.jsonl:9:"):
        agreement.load(path)


# --- the command


def _fake_github(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    prs = [_pr(1, f"{1:040d}"), _pr(3, f"{3:040d}"), _pr(10, "e" * 40)]
    comments = {1: [_scorecard(True)], 3: [_scorecard(True)], 10: [{"body": "hi", "user": PERSON}]}
    reviews = {1: [_review("APPROVED")], 3: [_review("CHANGES_REQUESTED")]}

    def merged(token: str, repo: str, limit: int) -> list[dict[str, Any]]:
        calls.append(f"merged {limit}")
        return prs[:limit]

    monkeypatch.setattr(github_history, "merged_prs", merged)
    monkeypatch.setattr(github_history, "pr_comments", lambda t, r, n: comments[n])

    def get_reviews(token: str, repo: str, n: int) -> list[dict[str, Any]]:
        calls.append(f"reviews {n}")
        return reviews[n]

    monkeypatch.setattr(github, "reviews", get_reviews)
    monkeypatch.setattr(outcomes, "label", lambda repo, window_days: list(_ledger().values()))
    for name in ("_request", "approve", "dismiss_review", "upsert_pr_comment", "set_status"):
        monkeypatch.setattr(github, name, lambda *a, **k: pytest.fail("must stay read-only"))
    return calls


def test_command_fetches_grades_and_saves_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = _fake_github(monkeypatch)
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    saved = tmp_path / "out" / "history.jsonl"
    code = cli.main(["agreement", str(tmp_path), "--repository", "o/r", "--json",
                     "--save-history", str(saved)])  # fmt: skip
    assert code == 0
    data = json.loads(capsys.readouterr().out)
    assert {g["pr"]: g["grade"] for g in data["graded"]} == {
        1: "correct approval", 3: "wrong approval"}  # fmt: skip
    assert data["skipped"] == [{"pr": 10, "reason": "no recorded auto-approval decision"}]
    assert "reviews 10" not in calls  # no reviews fetched for PRs without a decision
    assert [r.pr for r in agreement.load(saved)] == [1, 3]

    # offline, from the saved history: no token, no GitHub, same grades
    monkeypatch.delenv("GITHUB_TOKEN")
    monkeypatch.setattr(github_history, "merged_prs", lambda *a: pytest.fail("offline"))
    assert cli.main(["agreement", str(tmp_path), "--repository", "o/r", "--json",
                     "--history", str(saved)]) == 0  # fmt: skip
    again = json.loads(capsys.readouterr().out)
    assert again["graded"] == data["graded"] and again["summary"] == data["summary"]


def test_command_refuses_bad_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_github(monkeypatch)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("FORGE_GITHUB_TOKEN", raising=False)
    base = ["agreement", str(tmp_path), "--repository", "o/r"]
    assert cli.main(base) == 2
    assert "needs FORGE_GITHUB_TOKEN" in capsys.readouterr().err
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    assert cli.main([*base, "--limit", "0"]) == 2
    assert cli.main([*base, "--window-days", "0"]) == 2
    missing = tmp_path / "nope.jsonl"
    assert cli.main([*base, "--history", str(missing)]) == 2
    assert "cannot read the history" in capsys.readouterr().err


def test_github_failure_is_one_line_without_the_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_github(monkeypatch)
    monkeypatch.setenv("GITHUB_TOKEN", "sekrit")

    def boom(*a: Any) -> list[dict[str, Any]]:
        raise OSError("connection refused for sekrit")

    monkeypatch.setattr(github_history, "merged_prs", boom)
    assert cli.main(["agreement", str(tmp_path), "--repository", "o/r"]) == 2
    err = capsys.readouterr().err
    assert "connection refused" in err and "sekrit" not in err


def test_a_folder_that_is_not_a_clone_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    history = tmp_path / "h.jsonl"
    history.write_text(agreement.dumps(_records()), encoding="utf-8")
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    assert cli.main(["agreement", str(plain), "--repository", "o/r",
                     "--history", str(history)]) == 2  # fmt: skip
    assert "can't read the history of" in capsys.readouterr().err
