# Linked merge edits only its own comment

Status: **built** (bug fix). December 22, 2026.

Nothing here changes a locked spec, a score, a gate threshold, a status, or a fingerprint. Only which existing comment `forge linked-merge --post` edits changes.

User docs: [../linked-merge.md](../linked-merge.md).

## Problem

`forge linked-merge --post` keeps one comment per member PR. To find it again, `GitHubProvider.upsert_comment` and `GitLabProvider.upsert_comment` took the first comment (oldest first) whose body *contained* the marker `<!-- forge-linked-merge -->`. A reply that quotes or pastes Forge's comment contains the marker too, further down. When that reply came first in the list (or Forge's own comment had been deleted), Forge overwrote the reply with the set's table: a person's words disappeared, and the set's comment then lived in a comment authored by someone else.

PR #98 fixed the same bug for the scorecard publishers (`github.find_comment`, `gitlab.Client.upsert_note`, `bitbucket.upsert_pr_comment`). The linked-merge comment was not covered.

## Fix

Forge always writes the marker as the comment's first line (`f"{MARKER}\n{markdown}"`). A new private helper, `linked_merge._is_own_comment(body)`, accepts a body only when it starts with the marker (after leading whitespace). Both providers use it; GitLab still skips system notes.

This is #98's rule, written again in `linked_merge.py` rather than imported, so this change doesn't depend on #98 merging first.

## Behaviour that changes

| Situation | Before | After |
|---|---|---|
| A reply quoting Forge's comment comes before it | the reply is overwritten | Forge's own comment is updated |
| Only a reply quoting or pasting the comment exists | the reply is overwritten | a new Forge comment is posted |
| Forge's own comment exists and says the same | nothing written | nothing written |

No score, gate, verdict, commit status or JSON output moves. The `changed` list `apply` returns can now say "comment on …" where it previously said so for the wrong comment, and in the second row a new comment appears where a reply used to be edited.

## Trade-offs and assumptions

- **Starts-with, not author.** A comment someone writes that *starts* with the marker is still taken for Forge's. Checking the author would need the token's login, which a workflow `GITHUB_TOKEN` can't read from `/user`, and `--trusted-creator` is configured for statuses; reusing it for comments would post a fresh comment on every run when it's misconfigured. Kept the same rule as #98.
- **Existing hijacked comments stay.** A reply that Forge already overwrote keeps Forge's text; the next run posts a new Forge comment only if no comment starts with the marker. It does, so that overwritten reply stays Forge's comment from now on. Nothing restores the lost words.

## Tests

`tests/test_linked_merge_own_comment.py`: a reply quoting the comment ahead of Forge's own (GitHub, GitLab), a pasted marker alone (new comment posted on both), an unchanged own comment (no write), and GitLab system notes still skipped. All but the last fail on `main`.
