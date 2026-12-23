# Bitbucket lists longer than Forge reads fail closed

Status: **built**. December 23, 2026.

No locked spec changes. No score, dimension or gate rule changes. What changes is what `forge post-bitbucket` does when a pull request has more comments than Forge reads.

## Problem

`bitbucket._paged` follows a list's `next` links for at most 50 pages and then returns what it has, with no sign that it stopped early. Its one caller, `upsert_pr_comment`, looks through the list for Forge's own scorecard comment and posts a new one if it doesn't find it. With 100 comments a page, a pull request with more than 5,000 comments, and Forge's comment past the first 5,000, looks like one without Forge's comment: every run posts another scorecard comment, and since each new one is also past the cut, the next run posts yet another.

This is the same silent stop that open PR #179 fixes for `http.numbered_pages` (GitHub and GitLab lists).

## Change

- `_paged` takes a `limit` (default 50, as before). If the last page it reads still has a `next` link, it raises `bitbucket.PageLimitError` instead of returning part of the list. Bitbucket's `next` link says whether more is left, so no extra request is needed (unlike #179, which reads one more numbered page).
- `PageLimitError` is a `ValueError`. `platform_post.post` already catches `ValueError` around the comment ("never fail the gate over a comment"), so the run prints `forge: could not comment on Bitbucket PR #N: …`, posts no comment, and still sets the build status and returns the same exit code.
- `PageLimitError` is defined in `bitbucket.py`, not imported from #179, because #179 isn't on `main`.

## What can change

- Scores, gates, the build status and exit codes: unchanged.
- The Bitbucket scorecard comment: on a pull request whose comment list has more than 50 pages, Forge now posts nothing and logs why, where before it could post a duplicate comment on every run. Lists of 50 pages or fewer behave exactly as before.

## Trade-offs

- Failing closed means a very long pull request gets no updated scorecard comment, only the build status. A duplicate comment on every run is worse, and the status carries the verdict.
- Reading more pages instead was rejected: a cap is still needed somewhere, and the comment isn't worth an unbounded number of requests.

## Follow-ups

- If #179 merges, `bitbucket.PageLimitError` can become an alias of `http.PageLimitError`.
- Open PRs that add new `_paged` callers (activities, statuses) get the same behaviour; each should check how its caller handles `ValueError`.
