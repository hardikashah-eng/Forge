# PR comment size cap

Status: **built**. December 21, 2026.

## Problem

`github.upsert_pr_comment` sent the report as it was. GitHub rejects an issue comment whose body is over 65,536 characters with `422 Unprocessable Entity`. The CLI catches the error (a comment must never fail the gate) and moves on, so the previous scorecard comment stays on the PR. On a big PR, reviewers then read the last verdict that happened to fit, not the current one.

The report already caps each table at 50 rows, but a scorecard has many tables (every dimension, every language, folded hygiene findings) plus `score_extras` from command modules, and long messages, so it can still go over.

## What changed

`upsert_pr_comment` now posts `github.fit_comment(markdown, marker)`:

1. If the body (marker included) fits in `COMMENT_BUDGET` (60,000), it is sent unchanged.
2. Otherwise table rows and list items, the least important part, are dropped from the bottom up. The verdict heading, section headings, table headers, `<details>` tags and the footer (base, head, policy, fingerprint) stay. A note replaces the first dropped row: "**N more items not shown:** GitHub limits a comment to 65,536 characters. The full report is in the workflow run's log and job summary." It is its own paragraph, so it never runs into a table.
3. If dropping every row isn't enough (one huge paragraph or code block), the body is cut at a line from the top, with an open code fence and open `<details>` closed so the note shows.

The marker is the first line and is never cut, so the next push still finds and updates the same comment. The change-set comment (`CHANGESET_MARKER`) goes through the same path.

## Decisions

- **Counted in UTF-16 code units.** GitHub counts characters; Python's `len` counts code points. UTF-16 units are never fewer than either, so the cap holds whichever GitHub uses. An emoji counts as 2.
- **60,000, not 65,536.** About 8% margin for anything counted differently (line endings, normalization). The report never needs the last few thousand characters.
- **Fixed in the GitHub adapter, not in `report.py`.** Every caller of `upsert_pr_comment` (score, post, check, changeset) gets it, and the report stays the full text for the log, job summary and `--markdown-out`.
- **Rows go bottom-up.** Earlier sections (defects, then hygiene) keep their rows longest. The cut point can fall inside a folded `<details>` block; the note is then inside that block, where the missing rows were.

## Not changed

- There is no check-run path on `main` (the gate uses commit statuses, whose description is already cut to 140 characters), so there was no `output.summary` to cap.
- Bitbucket and GitLab comments have their own adapters and limits; not touched here.
