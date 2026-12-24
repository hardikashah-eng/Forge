# Mutation testing: `return-none` on a wrapped `return (`

Status: **built** (bug fix to FRG-05, [mutation testing on changed lines](2026-12-21-mutation-changed-lines.md)). December 22, 2026.

Nothing here changes a locked spec. Mutation testing is evidence shown on the scorecard, never scored, never gated and never in the scorecard's fingerprint.

## Problem

Ruff and Black wrap long return values like this (shortened here, so not as a formatter
would leave it):

```text
def between(x: int, lo: int, hi: int) -> bool:
    return (
        lo < x
        and x < hi
    )
```

The `return-none` mutant belonged to the `return` line (line 2): that is the line it was
grouped and filtered under. But its replaced text was the value, which starts on line 3, so
`Mutant.line` said 3. The `per_line` limit counted kept mutants by `Mutant.line`, so:

- With lines 2–4 changed and the default `per_line=1`, line 2's `return-none` (reported as
  line 3) used up line 3's slot. The boundary mutant on `lo < x`, the operator weak tests
  most often miss, was never made. Forge reported 2 mutants on 2 lines instead of 3 on 3.
- With only line 2 changed (say `x = (` became `return (`), the mutant was reported at
  line 3, an unchanged line.
- With another mutant on the `return` line (`m = 0; return (`), line 2 could keep more
  than `per_line` mutants.

## Fix

- When the value starts on a later line than `return`, the `return-none` mutant replaces
  the whole statement with `return None`. It now starts on the `return` line, so it is
  counted, reported and mapped to tests on the line it belongs to.
- A return whose value starts on the `return` line (by far the common case) is unchanged:
  same span, same `None` replacement, so the same mutant keys and the same evidence
  fingerprint.
- `mutants_for` counts kept mutants per line it is grouping, not by `Mutant.line`, so no
  future operator can take another line's slot this way.

## What changes for users

Only for PRs that change a wrapped `return (` line or the first line of its value:

- `forge mutation` and the MCP `mutation` tool can make one more mutant (the value line's
  own), so `lines`, the mutant counts, the mutation score and the evidence fingerprint can
  change, and a PR near `max_mutants` can go over budget (`n/a`).
- The scorecard's "Mutants no test caught" table shows the wrapped `return-none` at the
  `return` line, as `return ( … )` → `return None`.
- No score, gate or scorecard fingerprint changes: mutation evidence is informational.

## Trade-offs

- The wrapped case shows the whole statement as the original text rather than only the
  value. That is the honest span of what is replaced; the alternative (keeping the value's
  span but reporting another line) would make `line` and `col` disagree, and `apply` uses
  them.
- Evidence files made before this fix still load (their fingerprints are of their own
  contents); a rerun on the same PR can give a different fingerprint.
