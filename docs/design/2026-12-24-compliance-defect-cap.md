# Compliance report: mark the Defects cell when the test-integrity cap applied

**Status:** proposed · **Area:** `forge check` Markdown (`src/forge/report.py`)

## Problem

Removed, skipped and weakened tests are defect-tier findings, and their points are capped
together at `policy.caps.integrity` (40 by default). `compliance.py` records that cap as
`TierTotals.integrity_capped`. There is no `defect_capped` flag.

The per-language table in the Compliance report (`forge check`, its PR comment and CI
summary, and MCP `check_compliance`'s `markdown`) marks a capped cell with "(capped)" by
looking up `<tier>_capped`. For the Defects cell that is `defect_capped`, which never exists,
so the cell was never marked. A PR that removes three tests showed:

```text
| python | 60 | 3 · −40 | — | — | 0 | lint, format, typecheck |
```

above three rows of −20 each, with nothing saying why they add up to 40. The Hygiene and
Cosmetic cells, whose flags do exist, were marked as intended.

## Change

`_tier_cell` asks a private helper, `_tier_capped(result, tier)`, which reads
`integrity_capped` for the defect tier and `<tier>_capped` for the others. The same row now
reads `3 · −40 (capped)`.

## What can move

- The Defects cell of `forge check`'s Markdown gains "(capped)" when test-integrity points
  went over the cap. Nothing else in the report changes.
- No score, gate, signal, fingerprint or JSON output changes: the report only renders the
  verdict.

## Trade-offs and assumptions

- "(capped)" on the Defects cell means part of its total was capped; other defects never are.
  The rows below still show each finding's own penalty, so both figures stay visible.
- Open PR #163 fixes the same lookup for the scorecard's Compliance rows in
  `dimensions/compliance.py` with its own private helper. This change leaves that file alone,
  so the two merge in either order. Sharing one helper (for example a method on
  `TierTotals`) is a small follow-up once both are in.
