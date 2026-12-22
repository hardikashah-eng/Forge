# Auto-approval withdraws its own approval when a later commit needs a person

## Problem

In `approve` mode, `autoapprove.for_pr` submits an approving review of the PR's head commit
when every condition holds. When a later push no longer qualifies, it only wrote "needs a
person" on the scorecard. Its approval of the earlier commit stayed.

GitHub keeps counting an approval of an older commit unless branch protection has
**Dismiss stale pull request approvals when new commits are pushed** turned on, and that
setting is off by default. So an agent could open a small, low-risk PR, get Forge's
approval, then push a change to `.github/workflows/`, a migration or a 2,000-line rewrite.
The gate status stays green when only the auto-approval conditions fail (protected paths,
`max_lines`, criticality), and Forge's old approval satisfied "1 approval required". The PR
could merge with no person having looked at it, which is exactly what `protected_paths`
promises can't happen.

Reproduced on `main` (25101e9) with a fake GitHub API: commit `aaa` qualifies and is
approved; commit `bbb` adds `.github/workflows/release.yml`, is held, and the only write is
the first `APPROVE`. The approval of `aaa` is still `APPROVED`.

## Change

- `github.dismiss_review`: `PUT /pulls/{pr}/reviews/{id}/dismissals`.
- `autoapprove.stale_approvals(reviews)`: Forge's own approving reviews: state `APPROVED`,
  the hidden `REVIEW_MARKER` in the body, and written by a bot (`type: Bot` or a login
  ending in `[bot]`). A person who pastes the marker, or another bot's approval (say a
  Dependabot auto-approve workflow using the same `github-actions[bot]`), is never matched.
- `autoapprove.withdraw`: when Forge doesn't approve the current commit, it dismisses each
  stale approval and adds one line to the scorecard note. `for_pr` calls it whenever it
  isn't approving: the decision doesn't qualify, or the mode is `dry_run`.

Failures (no permission to dismiss, a protected branch that restricts who may dismiss)
never fail the gate. The note says the earlier approval still counts toward merging and
names the branch protection setting that fixes it.

## Outputs that can change

- No score, dimension or gate verdict changes. The gate status is untouched.
- Scorecard comment: in `approve` and `dry_run` modes, a line when Forge withdraws (or
  can't withdraw, or can't list reviews to check) an earlier approval.
- GitHub reviews: Forge's own earlier approvals are dismissed when the current commit
  doesn't qualify. Required-review counts drop accordingly, which is the point.
- `dry_run` now makes one extra read (`GET /pulls/{pr}/reviews`) per scored commit.

## Trade-offs and assumptions

- An approval of an older commit is dismissed even when the decision qualifies in
  `dry_run`: in dry run Forge vouches for nothing, so approvals left from `approve` mode
  shouldn't keep counting.
- When the current commit qualifies in `approve` mode, older approvals are left alone:
  GitHub counts each reviewer's latest review, and the new approval replaces them.
- Forge's reviews are recognised by marker plus bot author, not by a configured login, so a
  GitHub App token (`forge app-token`, #57) works without configuration.
- With `mode: off`, `forge post` returns before `for_pr`, so approvals left from `approve`
  mode stay. Turning the feature off isn't treated as a judgement on open PRs.

## Limits and follow-ups

- If the gate workflow dies before `forge post` (say the tests job crashes), nothing runs
  for that commit, so nothing is withdrawn. The gate status for that commit is missing,
  which a required check already blocks on.
- `forge doctor` (#64) could warn when `approve` mode is on and stale approvals aren't
  dismissed by branch protection.
