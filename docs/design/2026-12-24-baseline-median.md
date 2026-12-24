# The baseline report's median is the median

December 24, 2026. Bug fix in `forge.baseline.write_report`.

## The bug

`forge baseline` writes `baseline.md` with a per-project summary row that has a
**Median score** column. It was computed as `sorted(scores)[len(scores) // 2]`. For an odd
number of scored PRs that is the median. For an even number it is the upper of the two
middle scores, not their midpoint: a project whose PRs scored 40 and 100 showed a median of
100. The default `--count` is 20, so a project whose PRs all scored hit this every time,
and the number always leaned toward the better half.

## The fix

Use `statistics.median` over the scored PRs and print it with `:g`, so a whole number reads
as before (`85`) and a midpoint between two scores reads as `87.5`. Unscored PRs are still
left out, and a project with no scores still shows `—`.

## What can change

- `baseline.md` from `forge baseline`: the Median score cell for any project with an even
  number of scored PRs. It moves down to the midpoint (or stays put when the two middle
  scores are equal), and may now carry `.5`.
- Nothing else: `baseline.csv`, the ranking table, ρ, the exit code, and every PR score,
  gate, fingerprint and locked spec are unchanged.

## Trade-offs and assumptions

- The midpoint can be a score no PR got (`87.5`). That is the usual meaning of a median,
  and the column is labelled as one; a "lower median" label would have kept integers but
  reads as a Forge-specific convention.
- The committed reports under `docs/baseline/` were written by the old code. They are left
  as they are, as records of those runs; a rerun will show the corrected medians.
