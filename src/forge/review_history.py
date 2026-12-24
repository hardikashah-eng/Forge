"""Review history of merged PRs, for the R1 "changes requested" outcome label.

Reverts are rare (0.33% of merged PRs in the December 19 pilot), so few labels exist to
judge Forge's scores against. What reviewers did is recorded on every PR: R1 marks a merged
PR that a reviewer sent back, by requesting changes or by reviewing it again after a push.

``fetch_github`` reads merged PRs and their reviews; ``save`` and ``load`` keep one JSON line
per PR (``{"sha", "pr", "changes_requested", "review_rounds"}``), so the outcome ledger stays
offline and reproducible once the history is fetched.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from forge import github, github_history

MIN_ROUNDS = 2  # reviewed at two or more head commits: a reviewer looked again after a push


class ReviewHistoryError(ValueError):
    """A review-history file that can't be read, naming the file and, for a bad row, its line."""


class Review(BaseModel):
    """One merged PR's review history: was it sent back before it merged?"""

    sha: str  # the PR's merge commit on the default branch
    pr: int
    changes_requested: bool
    review_rounds: int

    @property
    def sent_back(self) -> bool:
        return self.changes_requested or self.review_rounds >= MIN_ROUNDS


def _is_bot(user: dict[str, Any]) -> bool:
    return user.get("type") == "Bot" or str(user.get("login", "")).endswith("[bot]")


# GitHub's placeholder for deleted accounts: every deleted user reads as ``ghost`` (or as a
# null user), so the login no longer says who wrote the PR or the review.
_GHOST = "ghost"
# Review states GitHub won't let a PR's author submit on their own PR; a dismissed review
# was one of them. A review in one of these states is never the author's.
_NOT_THE_AUTHORS = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})


def _login(user: dict[str, Any]) -> str | None:
    """The account's login, or None when it is unknown (deleted, or no user given)."""
    login = user.get("login")
    return None if not login or login == _GHOST else str(login)


def _by_author(review: dict[str, Any], author: str | None) -> bool:
    """Could this review be the PR author's own? Yes when both logins match; when either
    account is unknown, only a comment-only review could be the author's."""
    login = _login(review.get("user") or {})
    if login is not None and author is not None:
        return login == author
    if login is not None or author is not None:
        return False  # one side is a known account the other can't be
    return review.get("state") not in _NOT_THE_AUTHORS


def reduce(pr: dict[str, Any], reviews: list[dict[str, Any]]) -> Review | None:
    """One PR's record from its submitted reviews. The author's own reviews and bots' don't
    count; a round is a distinct head commit someone reviewed. None if the PR has no merge
    commit. A pending review was never submitted, so nobody saw it: it doesn't count."""
    sha = pr.get("merge_commit_sha")
    if not sha:
        return None
    author = _login(pr.get("user") or {})
    people = [r for r in reviews if r.get("state") != "PENDING" and not _by_author(r, author)
              and not _is_bot(r.get("user") or {})]  # fmt: skip
    return Review(
        sha=str(sha), pr=int(pr["number"]),
        changes_requested=any(r.get("state") == "CHANGES_REQUESTED" for r in people),
        review_rounds=len({r.get("commit_id") for r in people if r.get("commit_id")}),
    )  # fmt: skip


def fetch_github(token: str, repository: str, limit: int = 1000) -> list[Review]:
    """The ``limit`` most recently updated merged PRs and their reviews."""
    out: list[Review] = []
    for pr in github_history.merged_prs(token, repository, limit):
        record = reduce(pr, github.reviews(token, repository, int(pr["number"])))
        if record is not None:
            out.append(record)
    return out


def save(records: list[Review], path: Path) -> None:
    """Write one JSON line per PR, ordered by merge commit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(records, key=lambda r: r.sha)
    path.write_text("".join(r.model_dump_json() + "\n" for r in ordered), encoding="utf-8")


def load(path: Path) -> dict[str, Review]:
    """The records ``save`` wrote, by merge commit. Raises ``ReviewHistoryError`` naming the
    file (and the line, for a row that isn't valid JSON or isn't a ``Review``)."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ReviewHistoryError(f"{path}: cannot read the review history: {exc}") from exc
    out: dict[str, Review] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = Review.model_validate(json.loads(line))
        except ValueError as exc:  # json.JSONDecodeError and pydantic's ValidationError
            raise ReviewHistoryError(
                f"{path}:{number}: not a review-history row ({_reason(exc)})"
            ) from exc
        out[record.sha] = record
    return out


def _reason(exc: ValueError) -> str:
    """One line for a bad row: pydantic's first error (field and message), or the JSON error."""
    if isinstance(exc, ValidationError):
        first = exc.errors()[0]
        field = ".".join(str(part) for part in first["loc"])
        return f"{field}: {first['msg']}" if field else first["msg"]
    return str(exc)


def load_optional(path: Path | None) -> dict[str, Review] | None:
    """``load``, or None when no review history was given (R1 is then never set)."""
    return load(path) if path else None
