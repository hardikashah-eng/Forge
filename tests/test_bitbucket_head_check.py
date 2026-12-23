"""Bitbucket: a REVIEW approval only counts while the PR still points at the scored commit.

GitLab's review_status already refuses an MR that has moved on; Bitbucket's didn't, so an
approval given after newer commits were pushed turned the old, unseen commit's status green.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from forge import bitbucket, cli

SCORED = "abc1234" + "def567890" + "0" * 24  # a full 40-character sha
NEWER = "fed9876" + "5" * 33


def _pr(head: str | None) -> dict[str, Any]:
    pr: dict[str, Any] = {
        "author": {"account_id": "dev"},
        "participants": [
            {"user": {"account_id": "a", "nickname": "ann"}, "approved": True,
             "participated_on": "2026-12-18T10:00:00+00:00"},
        ],
    }  # fmt: skip
    if head is not None:
        pr["source"] = {"commit": {"hash": head}}
    return pr


class _Api:
    def __init__(self, pr: dict[str, Any]) -> None:
        self.pr = pr
        self.calls: list[tuple[str, str, Any]] = []

    def __call__(self, auth: str, method: str, url: str, body: Any = None) -> Any:
        self.calls.append((method, url, body))
        if method == "GET" and url.endswith("/pullrequests/42"):
            return self.pr
        if method == "GET" and "/commit/" in url:
            return {"date": "2026-12-18T09:00:00+00:00"}
        return {}


def _review(
    monkeypatch: pytest.MonkeyPatch, pr: dict[str, Any], sha: str = SCORED
) -> tuple[str, str]:
    monkeypatch.setattr(bitbucket, "_request", _Api(pr))
    return bitbucket.review_status("Bearer t", "ws/repo", 42, sha, 1)


def test_approval_counts_when_the_pr_still_points_at_the_scored_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _review(monkeypatch, _pr(SCORED)) == ("success", "Forge: REVIEW approved by ann")


def test_bitbucket_short_hash_of_the_scored_commit_matches(monkeypatch: pytest.MonkeyPatch) -> None:
    # Bitbucket's pull request API gives the source commit as a 12-character hash.
    assert _review(monkeypatch, _pr(SCORED[:12]))[0] == "success"


def test_short_sha_argument_matches_the_full_head(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _review(monkeypatch, _pr(SCORED), sha=SCORED[:7])[0] == "success"


def test_approval_after_new_commits_does_not_approve_the_old_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state, description = _review(monkeypatch, _pr(NEWER[:12]))
    assert state == "pending"
    assert "moved on" in description and SCORED[:7] in description


def test_missing_head_is_not_taken_as_the_scored_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _review(monkeypatch, _pr(None))[0] == "pending"
    assert _review(monkeypatch, _pr(""))[0] == "pending"


def test_head_shorter_than_seven_characters_never_matches(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _review(monkeypatch, _pr(SCORED[:3]))[0] == "pending"


def test_points_at() -> None:
    assert bitbucket.points_at(_pr(SCORED[:12]), SCORED)
    assert bitbucket.points_at(_pr(SCORED.upper()), SCORED[:7])
    assert not bitbucket.points_at(_pr(NEWER[:12]), SCORED)
    assert not bitbucket.points_at(_pr(None), SCORED)
    assert not bitbucket.points_at(_pr(SCORED), "")
    assert not bitbucket.points_at({"source": "x"}, SCORED)


def test_post_bitbucket_leaves_a_moved_pr_in_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BITBUCKET_TOKEN", "t")
    api = _Api(_pr(NEWER[:12]))
    monkeypatch.setattr(bitbucket, "_request", api)
    card = tmp_path / "card.json"
    card.write_text(json.dumps({"gate": "review", "dimensions": []}))
    assert cli.main(["post-bitbucket", "--repository", "ws/repo", "--pr", "42", "--sha",
                     SCORED, "--scorecard", str(card)]) == 0  # fmt: skip
    status = next(b for m, u, b in api.calls if u.endswith("/statuses/build"))
    assert status["state"] == "INPROGRESS"
    assert f"/commit/{SCORED}/statuses/build" in next(
        u for m, u, b in api.calls if u.endswith("/statuses/build")
    )
