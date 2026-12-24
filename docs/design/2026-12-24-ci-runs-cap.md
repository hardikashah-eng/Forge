# CI history past GitHub's 1,000-run cap

## Problem

`forge ci-history` (`ci_history.fetch_github`) lists push-triggered Actions runs on a branch,
100 per page, for `--pages` pages (default 30, so up to 3,000 runs). The query is filtered by
`branch` and `event`. GitHub lists at most 1,000 results for a filtered runs query: page 11
comes back empty, with `total_count` 0. The loop read that empty page as the end of the history
and stopped, so the default never read more than 1,000 runs and said nothing.

Checked against Forge's own repository (read-only): with `status=completed`, 1,213 runs, page 10
had 100 runs and page 11 had none (`total_count` 0); without a filter, pages 11 to 13 had runs.
That the cap also applies to `branch` and `event` comes from GitHub's API docs as remembered, not
from a live check: Forge's own push history on `main` is under 1,000 runs. Page 11 of an
`event=pull_request` query, with 803 runs, did come back with `total_count` 0, the same shape.

What it cost: a repo whose pushes run five workflows has 1,000 runs after about 200 merges. CI
results for older commits were missing from the file, so `forge outcomes --ci-history` gave
their PRs no L4 ("broke main") label, and validation counted them as clean.

## Fix

After ten full pages, `fetch_github` continues in windows: it asks for runs with
`created=<=T`, where `T` is the oldest `created_at` read so far, and pages that window the same
way. `<=` keeps runs created in the same second as `T`. Runs seen twice are dropped by run `id`.
A full window that doesn't move `T` (more than 1,000 runs in one second) ends the read instead
of looping.

`--pages` still caps the number of requests. Up to ten pages, the requests are the same as
before.

The loop in `fetch_github` that builds the first ten URLs is unchanged; the windows are a new
private helper, `_older_runs`. That keeps this change clear of open PR #147, which rewrites those
URL lines to use `urlencode`.

## Trade-offs

- A page of the next window repeats the run(s) at `T`, so a window can return fewer than 100
  new runs per page. `--pages 30` reads up to 3,000 runs less a few repeats.
- The cap's size (10 pages of 100) is a constant. If GitHub changes it, reads past the old cap
  still work, only with more windows than needed.
- When `--pages` runs out while more history exists, the read still stops without saying so.
  Reporting that would change `fetch_github`'s return type; left for a follow-up.
