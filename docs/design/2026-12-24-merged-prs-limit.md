# Refuse a merged-PR limit below 1

## Problem

`github_history.merged_prs(token, repository, limit)` reads closed PRs page by page,
stops once it has `limit` merged ones, and returns `out[:limit]`. For `limit < 1` the
loop stops after the first page and the slice does the rest:

- `limit = 0` returns nothing;
- `limit = -N` returns the first page's merged PRs minus the last `N` of them.

Two commands pass a user's `--limit` straight through:

- `forge shadow-report --limit` (default 200) grades the PRs it gets back;
- `forge review-history --limit` (default 1000) saves their reviews for the R1 label.

`--limit -1` is a common way to write "no limit". Here it quietly grades or saves about
99 PRs, chosen by where page 1 ends, and exits 0. A review-history file written that way
then feeds R1 labels in replay, validate and the proof report with most PRs missing.

## Change

`merged_prs` raises `ValueError("merged PRs: limit must be at least 1, got N")` before
any request when `limit < 1`. Positive limits behave exactly as before.

## Why here

Both commands that parse `--limit` (`commands/shadow.py`, `commands/ci_history.py`) are
being changed by open PRs, so the check sits in the one function they share. It also
covers any other caller of `merged_prs` or `review_history.fetch_github`.

## Trade-offs

- The refusal surfaces as a Python `ValueError` (traceback, exit 1) rather than a one-line
  exit 2, because the command modules that would turn it into one are out of scope here.
  It happens before any GitHub request and before any file is written.
- `shadow-report` labels the clone's outcomes before it calls `merged_prs`, so that work
  is done before the refusal. Moving the check earlier means editing `commands/shadow.py`.

## Follow-ups

- Have `shadow-report` and `review-history` check `--limit` themselves and exit 2 with
  one line (or catch `ValueError` next to the HTTP error handling in #155).
