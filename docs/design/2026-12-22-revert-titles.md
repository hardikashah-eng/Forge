# Outcome ledger: a revert by title labels the PR it reverted

Status: **built**. December 22, 2026.

## Problem

The outcome ledger gives a PR its L1 "reverted" label when a later PR is titled
`Revert "<title>"`. It looked the title up in a map that kept the **first** PR ever merged
with that title. Titles repeat ("Bump dependencies", "Update the lockfile", "Fix flaky test"),
so when the second "Bump the lockfile" was reverted, the first one got the label and the PR
that was really reverted got none. GitHub's revert button makes this worse: its commit also
says `This reverts commit <sha>`, so the right PR got L1 from the sha and the wrong, older PR
got a second, false L1 from the title.

L1 is a headline, high-confidence label: it feeds `Outcome.positive`, so the backtest's
precision, recall and lift, `forge proof` replays, `forge shadow-report` grading, drift checks
and the MCP outcomes tool all counted a false positive and missed a true one.

## Change

`_Ledger._reverted_by_title` picks the target among PRs merged **before** the revert in
first-parent order:

1. a PR whose title matches and whose number is the `(#N)` inside the quotes (GitHub's revert
   of a squash merge quotes `Revert "Bump the lockfile (#3)"`), else
2. the **latest** earlier PR with that title.

A title that matches no earlier PR labels nothing, as before. A revert of a revert still
labels the revert it undid.

## Trade-offs and assumptions

- "Latest earlier" assumes people revert recent work. Reverting an older one of two
  same-titled PRs, with no `(#N)` and no `This reverts commit` line, still picks the newer
  one; the sha line, when present, labels the right PR as well.
- A `(#N)` only wins when that PR's title matches too, so a quoted issue number can't send the
  label to an unrelated PR.
- The lookup scans the PR list once per revert PR. Reverts are rare, so this stays cheap.
- `by_title` stays as the index of known titles, to keep this change off the lines other open
  PRs edit in `outcomes.py`.
