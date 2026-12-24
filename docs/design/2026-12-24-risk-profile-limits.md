# Risk profile criticality limits

Status: **built** (bug fix). December 24, 2026.

No locked spec changes. A reviewed `.forge/risk-profile.yaml` whose criticality values are all numbers from 0 to 1 scores exactly as before. One whose values aren't is now refused when it is read.

User docs: [../risk-profile.md](../risk-profile.md).

## Problem

Criticality comes from the reviewed risk profile and is "between 0 and 1" (docs/scoring.md). Nothing checked that. Each reader turned a rule's `score` (or the `default`) into a number with `float()`, which also accepts `.nan`, the plain string `nan`, `.inf` and negatives:

- **Custom dimensions.** `applies_to.profile_min_criticality` and `file_present`'s `when_changed` keep units with `criticality >= floor`. NaN compares false with everything, so a critical path marked `.nan` dropped out: a traceability dimension that blocks an untraced change to `src/brake/**` reported "doesn't apply to this change" and passed. A negative score did the same.
- **Risk.** `Fraction(str(nan))` raised `ValueError: Invalid literal for Fraction: 'nan'`, so `forge score` crashed with no hint of the profile. A negative score gave a negative Risk (-21, pass); a score of 5 gave Risk 105, off the 0 to 100 scale.
- **Breaks.** The same `Fraction` crash whenever a break was weighted.

#182 closes the same hole for `auto_approve.max_criticality` in policy.py.

## Change

A new module, `forge.risk_profile`, reads the profile once and refuses it with `ProfileError` (a `ValueError`) when the file doesn't parse, isn't a mapping, or holds a `default` or rule `score` that isn't a number from 0 to 1 (booleans and text included). The message names every bad value, for example `rules[0] (src/brake/**) score is nan`.

- Risk checks the profile first, before it looks for code, so an unusable profile holds every PR, including one that changes no code.
- Breaks: `criticality()` checks it for each changed file, and `Breaks.run` turns the error into the refusal (kept out of `Breaks.score`, already at complexity 41).
- Custom dimensions read it through `risk_profile.load`; `run_all` turns the error into that dimension's result.

In every case the dimension's score is `n/a`, its gate is the policy's `on_check_error` (block by default) and its reason starts "refused to score:". The existing readers (`risk.criticality`, `breaks.criticality`, `custom_dimensions.criticality`) and their signatures are unchanged.

## Scores and gates that can move

Only for repositories whose reviewed profile holds a value outside 0 to 1:

- Risk: a crash, a negative score or a score above 100 becomes `n/a` with gate `on_check_error`.
- Breaks: a crash or a score becomes `n/a` with gate `on_check_error`, when the PR changes a code file that exists at the base.
- Custom dimensions that read criticality: a silent "doesn't apply" pass becomes `on_check_error`.
- The overall gate, and so auto-approval (which needs the gate to pass), follows.

## Trade-offs and assumptions

- 0 and 1 are both allowed; the range comes from docs/scoring.md. A profile that used scores above 1 on purpose now fails closed until it is rescaled.
- Numeric text such as `'0.5'` is still accepted, as before; `true`/`false` are refused although `float(True)` is 1.
- A missing `score` keeps each reader's existing fallback; only values that are present are checked.
- Risk reads the profile on every PR now, even ones with no code, so the refusal is never skipped.

## Limits and follow-ups

- `autoapprove.load_profile` still reads the profile itself. Through the gate it is held whenever Risk runs and `on_check_error` isn't `pass`; with Risk disabled or `on_check_error: pass`, `autoapprove.decide` would still compare `nan > max_criticality` as false. A follow-up should have it call `risk_profile.load`.
- `drift.detect` reads the live profile on its own and isn't checked here; it only proposes changes.
