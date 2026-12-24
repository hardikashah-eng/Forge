"""R1 review history: deleted accounts and unsubmitted (pending) reviews."""

from typing import Any

from forge import review_history

DEV = {"login": "dev", "type": "User"}
ALICE = {"login": "alice", "type": "User"}
GHOST = {"login": "ghost", "type": "User"}  # GitHub's stand-in for every deleted account


def _pr(user: dict[str, str] | None) -> dict[str, Any]:
    return {"number": 7, "merge_commit_sha": "m" * 40, "user": user}


def _review(user: dict[str, str] | None, state: str, commit: str) -> dict[str, Any]:
    return {"user": user, "state": state, "commit_id": commit}


def _reduce(pr: dict[str, Any], reviews: list[dict[str, Any]]) -> tuple[bool, int]:
    record = review_history.reduce(pr, reviews)
    assert record is not None
    return record.changes_requested, record.review_rounds


def test_a_deleted_reviewer_still_requests_changes_on_a_deleted_authors_pr() -> None:
    # Two different deleted accounts look alike; the author can't request changes on their
    # own PR, so this review is someone else's and the PR was sent back.
    for author, reviewer in ((None, None), (GHOST, GHOST), (None, GHOST), (GHOST, None)):
        reviews = [_review(reviewer, "CHANGES_REQUESTED", "a")]
        assert _reduce(_pr(author), reviews) == (True, 1), (author, reviewer)


def test_approvals_and_dismissed_reviews_from_deleted_accounts_count_as_rounds() -> None:
    reviews = [_review(None, "DISMISSED", "a"), _review(GHOST, "APPROVED", "b")]
    assert _reduce(_pr(None), reviews) == (False, 2)


def test_a_comment_that_may_be_the_deleted_authors_own_reply_is_not_a_round() -> None:
    reviews = [_review(None, "COMMENTED", "a"), _review(GHOST, "COMMENTED", "b")]
    assert _reduce(_pr(GHOST), reviews) == (False, 0)
    # A known account on either side can't be the same person as an unknown one.
    assert _reduce(_pr(DEV), reviews) == (False, 2)
    assert _reduce(_pr(None), [_review(ALICE, "COMMENTED", "a")]) == (False, 1)


def test_a_pending_review_was_never_submitted_and_does_not_count() -> None:
    reviews = [
        _review(ALICE, "COMMENTED", "a"),
        _review(ALICE, "PENDING", "b"),
        _review(None, "PENDING", "c"),
    ]
    assert _reduce(_pr(DEV), reviews) == (False, 1)
    record = review_history.reduce(_pr(DEV), reviews)
    assert record is not None and not record.sent_back


def test_the_author_and_bots_are_still_left_out() -> None:
    bot = {"login": "lint[bot]", "type": "Bot"}
    reviews = [_review(DEV, "COMMENTED", "a"), _review(bot, "CHANGES_REQUESTED", "b")]
    assert _reduce(_pr(DEV), reviews) == (False, 0)
