# `|| :` after a test command counts as ignoring failures

## Problem

Test bypass (`forge.bypass`) flags a CI test command that now ignores its own failure
(`ci-test-ignored`). Its pattern lists the shell's no-op `:` next to `true` and `exit 0`,
but the whole group is followed by `\b`. A word boundary can't follow `:` unless a letter
or digit comes next, so `pytest -q || :` (the usual shorthand for `|| true`) never matched.
A PR that added it to a workflow passed Compliance: no bypass finding, gate PASS.

## Change

`:` is matched on its own, ended by anything that ends a shell word: a space, `;`, `)`, a
quote or the end of the line. It is not matched when a name or path continues it (`:foo`,
`::`, `:/x`). `true`, `exit 0` and `echo` keep their old rules.

## What can move

- **Compliance**: a PR that appends `|| :` to a test command in a CI file now gets a
  `ci-test-ignored` finding (40 points, `test_bypass`), so its score drops to at most 60
  and its gate goes to BLOCK, or REVIEW with a `Forge-Test-Change` trailer. The overall
  scorecard gate follows Compliance.
- Nothing else: no other detector, dimension or spec changes.

## Trade-offs and assumptions

- A workflow that already had `|| :` at the base isn't flagged; only newly added ones are,
  as for `|| true`.
- `:` followed by `-` or `.` is left alone; neither is a shell word boundary in practice,
  so a no-op written that way would still be missed.
