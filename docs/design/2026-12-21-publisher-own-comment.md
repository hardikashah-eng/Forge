# Publishers edit only Forge's own comment

Status: **built** (bug fix). December 21, 2026.

Nothing here changes a locked spec, a score, a gate or the scorecard's fingerprint. Only which existing comment `forge post`, `forge post-bitbucket` and `forge post-gitlab` (and the change-set comment) update.

## Problem

Forge keeps one scorecard comment per PR and finds it again on every push by a marker: `<!-- forge-scorecard -->` on GitHub and GitLab, `[//]: # (forge-scorecard)` on Bitbucket, `<!-- forge-changeset -->` for the change-set comment. Forge always writes the marker as the comment's first line.

The lookup asked only whether the marker appeared *anywhere* in a comment, and took the first match in API order (oldest first). So any earlier comment that carries the marker further down was taken for Forge's:

- a reply that quotes the raw scorecard (`> <!-- forge-scorecard -->` …) or pastes it into a code block to argue with a score;
- on Bitbucket, a threaded reply or an inline comment that pasted the scorecard whole, or a deleted comment whose text the API still returns;
- on GitLab, a reply in the scorecard's thread that quotes it.

Forge then PUT/PATCHed the new scorecard over that comment. Where the token can edit other people's comments (GitHub lets anyone with write access edit comments, so a token with write permission usually can), the reviewer's words were silently replaced and Forge's own, stale scorecard stayed up. Where it can't (Bitbucket and GitLab usually), the post failed with 403 and the run errored, so no fresh scorecard was posted at all.

## Fix

A comment is Forge's only when its body, leading whitespace aside, **starts with** the marker. A quote starts with `> `, a reply with its own words, a code block with a fence, so none of them match.

On Bitbucket, a comment that is a reply (`parent`), inline (`inline`) or `deleted` is also skipped: Forge's comment is always a top-level, non-inline one. On GitLab, system notes were already skipped; a note's `type` is **not** used, because GitLab turns Forge's own note into a `DiscussionNote` as soon as anyone replies to it.

`github.find_comment` keeps its signature; `bitbucket.is_forge_comment` and `gitlab.is_forge_note` are new.

## What can change

- Outputs: on a PR where someone quoted the scorecard before, Forge now updates its own comment instead of theirs; where only quotes carry the marker (Forge's own comment was deleted), Forge posts a new comment instead of editing a quote.
- Exit codes: a Bitbucket or GitLab post that failed with 403 on someone else's comment now succeeds.
- Scores, gates, statuses, fingerprints: unchanged.

## Trade-offs and assumptions

- Assumes every Forge comment begins with its marker. That has been true of every version on `main` (`with_marker`, and the Bitbucket and GitLab bodies); PR #80's `fit_comment` keeps the marker first too.
- A comment that someone pasted whole, starting with the marker line, as a top-level comment still looks like Forge's. Telling it apart needs the author: the token's own user (`GET /user` on each platform) compared with each comment's author. That costs an extra API call per post and fails for some token kinds, so it is left as a follow-up.
- Leading whitespace is ignored, in case a platform ever normalises the body's start.
