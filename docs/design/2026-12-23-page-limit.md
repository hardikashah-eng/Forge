# Refuse a paged list cut short at the page limit

Status: **built**. December 23, 2026.

No locked spec changes. No scorecard dimension, score, gate rule or fingerprint changes.

## Problem

`http.numbered_pages` reads GitHub and GitLab list APIs 100 items a page, for at most 50 pages. When all 50 pages were full it stopped and returned the first 5,000 items as if they were the whole list. Nothing told the caller the list was cut short.

Every caller uses the list to find something that may sit at the end:

| Caller | What it looks for | What a cut-short list did |
|---|---|---|
| `gitlab.Client.upsert_note` (`forge post-gitlab`) | Forge's own note | posted a second note on every run |
| `linked_merge` GitHub and GitLab `upsert_comment` | Forge's linked-merge comment | posted a second comment on every run |
| `linked_merge.GitHubProvider.fetch` reviews | each reviewer's newest review (oldest first) | could miss a newest "changes requested" and count an older approval |
| `github.reviews` (`forge post`, `forge approve`) | the approvals for the REVIEW verdict | `approval.evaluate` saw the oldest 5,000 reviews only |
| `linked_merge` statuses (GitHub and GitLab) | the newest status per context | could miss a failing context, or Forge's own newest status on GitLab (ascending order) |
| `github.statuses`, `github.pr_files`, `github_history`, `review_history.fetch_github` | the newest gate status; files; report data | partial data, silently |

Reproduced on `main` with the HTTP layer faked: 5,050 notes with Forge's note last made `forge post-gitlab` POST a duplicate note. A PR with an approval, 4,999 comment reviews and then a "changes requested" from the same reviewer came back from linked merge as approved by that reviewer.

The lists are rarely that long (bot-heavy PRs, long-lived MRs), so this is an edge case. When it happens, it fails open for reviews and repeats a comment on every run.

## Fix

`numbered_pages` now stops at the first page with fewer than 100 items, and after 50 full pages it reads one more. If that page is empty, the list was complete and is returned as before (a list of exactly 5,000 still works). If it has items, it raises `http.PageLimitError`.

Stopping at a short page is what `github.upsert_pr_comment`, `ci_history` and linked merge's check-run loop already do. It saves the trailing empty request on every list. It's also needed for the raise: several test fakes answer any URL containing `page=1`, and `per_page=100` contains it, so they serve the same short page forever. Before, that ran silently to 50 copies.

`PageLimitError` subclasses `ValueError`, so each caller's existing error handling decides what happens. No caller needed an edit:

- **Comments** (`forge post`, `forge post-gitlab`): the publishers already catch `ValueError` with "never fail the gate over a comment". The comment is skipped with a message on stderr, and the commit status is still set. One missing comment update beats a duplicate on every push.
- **Linked merge**: `forge linked-merge` already catches `ValueError` and exits 2 with the message. It sets no status and edits no comment. That's fail-closed: no merge decision from a partial review or status list.
- **`forge post` / `forge approve` review status**: `github.reviews` raises, which isn't caught, so the command fails and sets no status. A REVIEW verdict stays unapproved instead of being decided from the oldest 5,000 reviews.
- **Reports** (`forge shadow` through `github_history`, `forge review-history` through `review_history`): the run stops with the error instead of reporting on part of the data.
- **Files** (`github.pr_files`, auto-approval): GitHub serves empty pages past 3,000 files, so this list never reaches the limit. Nothing changes there.

## Trade-offs and assumptions

- **Fail closed rather than raise the cap.** A higher cap only moves the edge. Raising keeps the safety bound against an API that never returns an empty page, and makes the cut visible.
- **One extra request** only when a list fills all 50 pages. Every other list now costs one request less.
- **A short page ends the list.** GitHub and GitLab fill every page but the last to `per_page` (100 is the maximum for both), and other Forge loops already rely on that. An API that served a short page mid-list would now be read only that far.
- **`github.statuses` for `forge approve` reads newest first**, so a cut there only dropped old statuses. It raises too now. GitHub keeps at most 1,000 statuses per context on a commit, so this needs more than five contexts at that cap.
- **Not changed:** Bitbucket's `_paged` has the same silent 50-page stop. It's in `bitbucket.py`, which open PRs edit. `GitHubProvider._check_runs` and `github_history.merged_prs` keep their own loops. `merged_prs` takes a `limit` on purpose.
