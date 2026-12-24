# Penalty dimensions charge violations, not good values (2026-12-21)

## Problem

A custom dimension with `method: penalty` subtracted `points × value` for every signal whose
collector returned no findings. Two collectors return 1 when the PR did the right thing:
`file_present` (the required file was changed) and `requirement_ids` (share of units traced).
In a penalty dimension they cost the most points exactly when the evidence was there, and
nothing when it was missing. Separately, every value signal (`diff_stats`, `history`, …)
showed `points = 0` on the scorecard while the score lost `points × value`.

## Decision

A collector's `Measured` result carries an optional `violations` count. `pattern` counts its
findings, `file_present` counts 1 when the required file is missing, and `requirement_ids`
counts untraced units (and lists them as findings). When `violations` is unset, the value is
the count, so lines, files and commits keep costing what they did. `_penalty` charges
`points × violations` and shows that same cost on the signal.

## Effects

- Penalty dimensions with `file_present` or `requirement_ids` signals: scores and gates change
  (they now go down when evidence is missing, not when it is present), with findings listed.
- Penalty dimensions with count signals: same score; the signal's `points` now shows the cost,
  so the fingerprint changes.
- Penalty dimensions built only on `pattern`, and every `weighted` dimension: unchanged.
- Built-in dimensions: unchanged.

## Trade-offs

- `file_present` names the first unit that required the file as the finding's path; listing
  every unit would repeat one violation.
- Fractional values (`profile_criticality`) stay as they were: `points × criticality`.
