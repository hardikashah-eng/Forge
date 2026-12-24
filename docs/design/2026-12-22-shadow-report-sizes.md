# shadow-report: size and churn from the clone

Status: **built** (bug fix). December 22, 2026.

Nothing here changes a locked spec, a dimension, a score or a gate. It changes only what `forge shadow-report` prints about PRs that were already merged.

User docs: [../shadow-mode.md](../shadow-mode.md#the-report).

## Problem

`forge shadow-report` grades the verdicts Forge recorded on merged PRs and prints the same table as `forge backtest`, including the baseline "flag the N largest PRs", the lift over it and the AUC of size as a predictor. It read each PR's size from `additions + deletions` on the PR objects that `github_history.merged_prs` returns. Those come from GitHub's *list pull requests* endpoint, which leaves out `additions`, `deletions` and `changed_files` (only the single-PR endpoint has them). So every row had `lines_changed = 0` and `files_changed = 0`:

- "Catch rate of flag the N largest PRs" was the catch rate of N PRs picked by commit hash order, because every size tied at 0.
- "Lift over size" compared Forge with that arbitrary pick.
- "size (lines changed)" AUC was always 0.5.

Churn was hard-coded to 0, so the churn baseline, its lift and the churn AUC were the same kind of artefact, although `docs/shadow-mode.md` said the churn baseline was left out.

The unit test for `rows()` fed PR objects that carried `additions`, which the real list never does, so it didn't catch this.

## Fix

`shadow.rows()` takes an optional `repo`, the clone the outcome ledger was read from (the command's `repo` argument, which it already had). With it, each graded PR is measured there exactly as `forge backtest` measures a replayed PR: its merge commit against its first parent, with `backtest._size` and `backtest._churn`. That works for squash merges (one commit on the default branch) and merge commits alike. Without `repo`, size comes from the PR object as before, now treating a missing or null field as 0 instead of failing on `null`.

## Trade-offs and assumptions

- Measuring in the clone, not with one extra API call per PR: no added rate-limit cost (up to `--limit`, default 200, calls) and the definition matches `forge backtest` and `forge replay`, so their baselines can be compared. The cost is a `git diff --numstat` and a `git log` per graded PR on the clone.
- Churn is now computed instead of left out, because the report already printed it and the clone holds what `backtest` needs. The doc sentence that said it was left out is updated.
- The merge commit's first parent is taken as the PR's base, as in `backtest`. For a rebase-merged PR, `merge_commit_sha` is the last rebased commit, so only that commit's size is counted (same limit as the ledger itself).
- A merged PR whose merge commit has no parent (a root commit) falls back to the PR object's fields.

## Limits and follow-ups

- `backtest._size` reads `git diff --numstat` without `-z`, so a renamed or quoted path counts in size but may be missed in churn's path list; open PR #73 changes that in `backtest.py` and this fix picks it up when it merges.
