# Findings whose message names a line still match after code moves

## Problem

Compliance charges only for findings that are new against the base. `split_new` matches
head findings to base findings on `Finding.key()`, which leaves out `Finding.line` so moved
code still matches. But the key kept the full message, and some tools write another line
number into it:

- mypy `no-redef`: `Name "f" already defined on line 4`
- ruff `F811`: ``Redefinition of unused `os` from line 1: `os` redefined here``

When a PR adds lines above such a pre-existing finding, the number in the message shifts,
the key no longer matches, and the old finding is charged as new (10 points for a mypy
defect in the reproduction: base had a duplicate `def f`, the head only added `X = 1` at the
top of the file; score 100 became 90).

## Change

`Finding.key()` replaces `line N`, `lines N`, `lines N-M` (any case) in the message with a
placeholder before matching. Nothing else changes: the stored message, sorting, tiers,
penalties and rendering all see the original text.

## Trade-offs and assumptions

- Two findings that differ only in the line their message names, on the same path, code and
  snippet, are now treated as the same finding. That is the same assumption the key already
  makes for `Finding.line`.
- Only the English `line(s) N` phrasing is normalised. Other numbers (`Line too long (95 > 88)`,
  argument positions) still count. Tools that embed `file:line:col` positions in messages are
  not covered; none of the runners on main were seen to do so.

## What can move

Compliance `new` findings, tier totals, the Compliance score and its gate can only go down
(fewer findings charged) for PRs that move code with such findings; `preexisting` goes up by
the same amount.
