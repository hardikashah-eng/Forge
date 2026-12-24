# Backtest report: PR titles with `|` keep their table row

## Problem

`forge backtest`, `forge replay` (its `backtest.md`) and `forge shadow-report` end with a
"Labelled PRs" table: one row per PR that was later reverted or otherwise labelled, with its
title. The title went into the row as is. A title that holds a pipe, such as
`Support a | b in filters`, split into an extra cell; GitHub drops cells past the header's
five, so the row showed `Support a` and lost the rest of the title. A line break in a title
(possible in the shadow report, whose titles come from GitHub) would end the row early.

## Change

`backtest._cell` puts a cell's text on one line and escapes `|` as `\|`, which GitHub's
table parser reads back as a literal pipe. The Title and Labels cells use it. Nothing else in
the report changes: every number, every other table and every row for a plain title is
byte-for-byte the same.

## Trade-offs

- A small private helper in `backtest.py` rather than a shared one: an open PR adds a shared
  table-cell module for other reports, and depending on it would make this fix wait for it.
  Once both merge, `_cell` can be replaced by it in a follow-up.
- Line breaks become spaces. The table can't show them, and keeping the row whole matters
  more than the break.
- Labels are escaped too, though today's labels never hold a pipe; it costs nothing and keeps
  both free-text cells safe.

## Not affected

Scores, gates, fingerprints, `backtest.jsonl`, `metrics.json` and the proof report's
numbers. Only the Markdown of the "Labelled PRs" table changes, and only for titles or
labels with `|` or a line break.
