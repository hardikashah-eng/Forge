# A qualification bar no case measured is not met

December 24, 2026. Bug fix in `forge.qualify.verdict`.

## The bug

`verdict` checks each set's pass rate against its bar (`regression_min`, `noop_min`,
`improvement_min`). It skipped a set that had no cases in the run, and only complained when
the regression set was missing. So:

- `forge agent qualify --case <one regression id>` passed one case and printed
  **QUALIFIED**, with the no-op bar (95% by default) never measured. `forge agent onboard`
  re-checks the report with the same function (`registry.judge`), so it onboarded the agent.
- A registry that sets `improvement_min` (say 0.5) had that bar ignored whenever the run had
  no improvement cases.

## The fix

A set whose bar is above zero must have been run. A bar with no cases behind it adds the
reason `<set>: no cases run, <bar> required`, so the agent doesn't qualify. A bar of `null`
(improvement's default) or `0` still needs no cases. A run with no regression cases keeps its
one existing reason, `the suite has no known-regression cases`.

## What can change

- `report.json` / `report.md` from `forge agent qualify`: `qualified` turns false, with the
  new reason, for a run that left out a set with a bar. The exit code is then 1.
- `forge agent onboard`: such a report is refused (or recorded as a rejection with
  `--record-rejection`).
- No PR score, gate, fingerprint, or locked spec changes. A full run of `suites/example.v1`
  qualifies as before.

## Trade-offs and assumptions

- A suite with no no-op cases can't qualify an agent under the default `noop_min`, unless the
  registry sets `noop_min: 0`. Mined suites (improvement cases only) already couldn't qualify
  on their own, because they have no regression cases.
- This checks that every required set was measured, not that every case of the suite ran. A
  `--case` run with one case of each set can still qualify. Recording the suite's case count
  in the report, and refusing partial runs, would close that; it changes the report's schema,
  so it is left for its own PR.
