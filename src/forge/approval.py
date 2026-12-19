"""Human approval of a REVIEW verdict, bound to the exact commit (and optionally verdict).

A REVIEW verdict leaves the gate's commit status **pending** until enough permitted people
have approved the PR *at that commit*. An approval of an earlier commit doesn't count, so
pushing anything new needs a new approval. With ``bind: verdict`` the approval's text must
also name the verdict, as ``Forge-Approve: <first 12 characters of the fingerprint>``, so
an approval can't carry over to a verdict that changed (say, after the target branch moved).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from forge.policy import ApprovalPolicy

WRITE_ACCESS = {"OWNER", "MEMBER", "COLLABORATOR"}


@dataclass
class Decision:
    approved: bool
    approvers: list[str]
    reason: str


def evaluate(
    reviews: list[dict[str, Any]],
    sha: str,
    author: str,
    policy: ApprovalPolicy,
    fingerprint: str | None = None,
) -> Decision:
    """Whether the reviews approve this commit (and verdict) under the policy.

    ``reviews`` are GitHub pull-request reviews in submission order. Each reviewer's latest
    review on this commit counts; a later "changes requested" or dismissal cancels an
    approval.
    """
    if not policy.required:
        return Decision(True, [], "approval not required by policy")
    token = f"Forge-Approve: {fingerprint[:12]}" if fingerprint else None
    latest: dict[str, dict[str, Any]] = {}
    for review in reviews:
        login = str((review.get("user") or {}).get("login", ""))
        if not login or review.get("commit_id") != sha:
            continue
        if review.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[login] = review
    approvers: list[str] = []
    blockers: list[str] = []
    for login, review in sorted(latest.items()):
        if not _permitted(login, review, author, policy):
            continue
        if review.get("state") == "CHANGES_REQUESTED":
            blockers.append(login)
        elif review.get("state") == "APPROVED":
            if policy.bind == "verdict" and (
                token is None or token not in (review.get("body") or "")
            ):
                continue
            approvers.append(login)
    if blockers:
        return Decision(False, approvers, f"changes requested by {', '.join(blockers)}")
    if len(approvers) >= policy.min_approvals:
        return Decision(True, approvers, f"approved by {', '.join(approvers)}")
    need = policy.min_approvals - len(approvers)
    what = f"`{token}` in the approval" if policy.bind == "verdict" and token else "an approval"
    return Decision(False, approvers, f"needs {need} more approval(s) of {sha[:7]} "
                    f"({what} from a permitted reviewer)")  # fmt: skip


def _permitted(login: str, review: dict[str, Any], author: str, policy: ApprovalPolicy) -> bool:
    if (
        login == author
        or login.endswith("[bot]")
        or (review.get("user") or {}).get("type") == "Bot"
    ):
        return False
    if policy.approvers:
        return login in policy.approvers
    return review.get("author_association") in WRITE_ACCESS
