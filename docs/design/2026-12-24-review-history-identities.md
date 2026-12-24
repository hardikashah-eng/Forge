# Review history: deleted accounts and pending reviews

## Problem

`review_history.reduce` builds the R1 ("sent back in review") record for one merged PR. It
drops the author's own reviews by comparing logins, and it counted every review it was given.
Two kinds of review were judged wrongly:

- **Deleted accounts.** GitHub shows a deleted account as a null user or as its `ghost`
  placeholder. When the PR's author was deleted, the author's login read as `None` (or
  `ghost`), so every review from another deleted account matched it and was dropped as a
  "self-review", including `CHANGES_REQUESTED`, which a PR's author can't submit on their
  own PR. Such a PR lost its R1 label.
- **Pending reviews.** The reviews endpoint returns the token owner's unsubmitted review with
  state `PENDING`. Nobody saw it, but its head commit counted as a review round, so one
  submitted review plus one pending review at a later commit read as two rounds: R1
  ("re-reviewed").

## Change

- A login is unknown when it is missing, null or `ghost`.
- A review is the author's own when both logins are known and equal. When either side is a
  known account, it isn't. When both are unknown, only a comment-only review can be the
  author's (a reply in a review thread is a `COMMENTED` review); `APPROVED`,
  `CHANGES_REQUESTED` and `DISMISSED` reviews never are.
- `PENDING` reviews don't count.

Reviews between known accounts are judged exactly as before.

## What moves

`forge review-history` output (`changes_requested`, `review_rounds`, and so R1) for PRs
whose author or reviewers were deleted, or where the token owner left a pending review. R1
then feeds the outcome ledger (`forge outcomes`, `forge validate`, `forge replay`) and the
proof report. No score, gate or verdict on a live PR reads this module.

## Trade-offs

- A comment-only review where both accounts are unknown is still dropped: it may be the
  deleted author's own reply, and counting it would invent re-review rounds. A real
  reviewer's comment-only review on such a PR is missed, as before.
- An existing `review-history.jsonl` keeps its old values until it is fetched again.
