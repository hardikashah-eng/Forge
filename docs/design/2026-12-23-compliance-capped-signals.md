# Compliance scorecard rows show the caps the score used

## Problem

The Compliance dimension turns its verdict into scorecard rows (`forge score`, `forge explain`, the PR comment). Two rows disagreed with the score next to them:

- **Test bypass.** The score takes `100 − min(bypass points, 40)` (spec `compliance.v2` step 6, `policy.caps.integrity`), but the row showed the uncapped sum. Two CI changes that switch tests off showed 80 points lost next to a score of 60.
- **Defects with test integrity.** Removed, skipped and weakened tests count as defects, and their total is capped at 40. The row's points were already capped, but it was never marked "(capped)", because the code looked for a `defect_capped` flag that doesn't exist. The cap is recorded as `integrity_capped`. Three removed tests showed 40 points lost next to three items of −20 each, with nothing saying why.

## Change

In `src/forge/dimensions/compliance.py`:

- The `tests.bypass` signal's `points` is `min(sum of penalties, ctx.policy.caps.integrity)`, the same figure `compliance._verdict` uses. Its `detail` is `capped` when the sum went over the cap. Otherwise it stays `declared` or empty, as before.
- The `<lang>.defect` signal's `detail` is `capped` when `integrity_capped` is set. A private helper, `_tier_capped`, maps each tier to its flag.

Item rows still show each finding's own penalty, so the table shows both the per-finding cost and the capped total.

## What can move

- Compliance **score and gate: no change.** Neither reads these signals.
- Scorecard JSON: the `tests.bypass` signal's `points` and `detail`, and the `<lang>.defect` signal's `detail`. These change only for PRs whose bypass penalties exceed the integrity cap, or whose test-integrity findings exceed it.
- The scorecard `fingerprint` hashes the dimension results, so it changes for exactly those PRs.
- Markdown (`forge explain`, the PR comment): those rows gain "(capped)", and the bypass row shows the capped points.

## Trade-offs

- When a bypass row is both capped and declared, `detail` says `capped`. The report renders only `capped` for Compliance rows. The declaration is still in the gate's reasons and in `extra.verdict.test_changes_declared`. No code reads `detail == "declared"`.
- The cap is read from `ctx.policy`, the same policy `compliance.check_in` scored with. The verdict itself doesn't record the capped bypass total.

## Not changed

`report.py`'s per-language tier table (`forge compliance` output) has the same missing `defect` mark. That file is part of open PRs, so it's left for a follow-up.
