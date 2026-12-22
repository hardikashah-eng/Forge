# SARIF results that report no problem are not findings

**Status:** proposed · **Date:** 2026-12-22

## Problem

SARIF 2.1.0 §3.27.9 gives every result a `kind`: `fail` (the default when `kind` is
absent), `pass`, `notApplicable`, `informational`, `review` or `open`. Only `fail`
says the rule found a problem. `pass` means it was checked and is fine, `notApplicable`
means the rule doesn't apply, and `informational` means the result is information only.
§3.27.10 adds that a result whose `kind` isn't `fail` has level `none`.

`sarif._finding` ignored `kind`, so Forge counted every result as a finding:

- A BinSkim-style report lists one `pass` result per rule it checked, with no `level`.
  With no level Forge defaults to `warning`, so a check that passed on an added line
  scored 10 (medium) and sent the PR to **review**.
- A `pass` result of a rule with `security-severity` 9.8 (CodeQL sets it on the rule)
  scored 40 (critical) and **blocked** the PR.
- The advisory table (`forge score --advisory`) listed passing checks as findings.

Reproduced on `main` (25101e9): a report with one `pass`, one `notApplicable` and one
`informational` result on `app/views.py` scored Security 60, gate block.

## Change

`sarif._finding` returns `None` for a result whose `kind` is `pass`, `notApplicable` or
`informational`, the same way it already does for a result with no file location. Every
reader goes through it: `sarif.load` (Security and the advisory table) and the SARIF
baseline in open PR #61, which calls `sarif._finding` itself.

Kept as findings, unchanged:

- no `kind`, and `fail`;
- `review` and `open`: the scanner couldn't decide, so a person should look;
- any value Forge doesn't know (wrong case, a number, an object). Dropping a result is
  the direction that can hide a problem, so only the three values that say "no problem"
  are dropped.

## What can move

- **Security:** score, gate, items and `pre_existing` for reports that contain
  `pass`, `notApplicable` or `informational` results. Scores and gates can only go down
  (fewer findings); a PR that went to review or block only because of passing checks now
  passes. Reports without such results score exactly as before.
- **Scorecard fingerprint:** changes wherever the Security result changes. The report
  hashes it records are unchanged.
- **Advisory table:** the count and rows leave out these results.

## Trade-offs

- `spec/scoring/security.v1.md` says which *findings* count but doesn't mention `kind`.
  It is merged and can't be edited, so this change reads "finding" as SARIF defines a
  problem. A later spec version should say so in its text.
- `review` and `open` results keep today's level rules (the result's level, else the
  rule's default, else `warning`) rather than SARIF's default of `none`, because the
  Forge spec spells those rules out and those results may be problems. Changing that is
  a policy choice for a new spec version.
- Dropped results aren't counted anywhere. A count of "checks that passed" could be added
  to the result's extras later if anyone wants it.
