# Bitbucket REVIEW approvals only count for the commit the PR points at

Status: **built** (bug fix). December 23, 2026.

No locked spec changes. Scores, fingerprints and the gate verdict are unchanged; what changes is the Bitbucket build status Forge sets for a REVIEW verdict.

User docs: [../bitbucket.md](../bitbucket.md).

## Problem

`forge post-bitbucket` turns a REVIEW verdict into a build status on the scored commit (`--sha`). With `review_approval.required`, `bitbucket.review_status` counts reviewers who approved after that commit's date, and sets SUCCESSFUL ("REVIEW approved by …") once there are enough.

It never checked that the pull request still pointed at that commit. GitLab's `review_status` does (`data["sha"] != sha` stays pending, "the MR has moved on"), and GitHub ties each review to a `commit_id`. On Bitbucket, a run for an older head (a queued pipeline, or an "approved" trigger carrying a stale `PR_SHA`) counted approvals given to newer commits, and marked the old commit SUCCESSFUL, approved by people who never saw it. If the source branch is later reset to that commit, it comes back with a green Forge status it never earned. The status description is also simply false.

## Change

- New `bitbucket.points_at(pr, sha)`: whether the PR's `source.commit.hash` is still `sha`. Bitbucket's pull request API gives a 12-character hash, and `--sha` may be short, so one must be a prefix of the other, case-insensitively; a missing hash, or either side under 7 characters, never matches.
- `bitbucket.review_status` checks it right after reading the PR, before reading the commit: if the PR has moved on, the status is IN PROGRESS with "Forge: REVIEW scored abc1234, but the PR has moved on", the same wording as GitLab.

## What can move

- Bitbucket REVIEW statuses for a commit that is no longer the PR's head: SUCCESSFUL becomes IN PROGRESS. The run for the new head sets that commit's own status as before.
- A PR whose API response has no source commit hash: IN PROGRESS instead of counting approvals (fail closed, as GitLab does with a missing `sha`).
- Nothing else: PASS and BLOCK statuses, the comment, GitHub and GitLab are untouched; exit codes stay 0 for IN PROGRESS.

## Trade-offs and assumptions

- Prefix matching accepts any `--sha` of 7+ characters that the head starts with. A 7-character prefix collision with a different head is possible in principle but needs a commit crafted for it, and the approval-date check still applies.
- Failing closed on a missing hash could leave a status IN PROGRESS if Bitbucket ever dropped the field; re-running the gate after the API is fixed clears it.
- Commit dates are set by whoever made the commit, so counting approvals "after the head commit's date" stays a weak check; resetting approvals on change (docs step 3) remains the real guard. Not changed here.
