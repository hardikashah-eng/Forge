# Calibration: a tie at the review threshold no longer floods review

Status: **built** (bug fix). December 22, 2026.

Nothing here changes a locked spec, a score or a gate. It changes only what `forge calibrate` and the calibration section of `forge proof-report` report.

## Problem

`forge calibrate` picks each dimension's review threshold on the middle 20% of rows so that at most the review budget (20% by default) of PRs goes to review ([validation-plan.md](../validation-plan.md), section 4). `_threshold` returns the weighted `1 - budget` quantile of the scores, and its docstring says PRs *above* it are flagged. The test split then flagged every PR whose score was **at or above** it (`s >= threshold`).

Riskiness is clamped to 0..1, so ties are common. A signal that sits at its good anchor for most PRs gives most PRs a score of exactly 0. With 90% of PRs at 0, the 80% quantile is 0, and `s >= 0` flags every PR. The calibration then reported:

- a review load of 100% at a 20% budget;
- a catch rate of 100%, because every positive was flagged;
- `half_caught_within_budget: yes` in the go / no-go checks, for a threshold that sends every PR to review.

Reproduction on `main`: 600 rows with one signal at riskiness 1 for 10% of PRs and 0 for the rest gave threshold 0.0, review load 1.0 and catch rate 1.0. With the fix the same rows give review load 0.1 and catch rate 0.4, so the go / no-go check is "no".

## Fix

Flag only scores strictly above the threshold (`s > threshold`), which is what `_threshold`'s docstring already says. With a weighted quantile, the weight strictly above the `1 - budget` quantile is at most `budget` of the total on the split the threshold was picked on, ties or not. The `DimensionFit.threshold` comment now says "above which", and the Markdown line reads "review above T" instead of "threshold T".

## What can change

- `forge calibrate` and `forge proof-report`: `test_review_load`, `test_catch_rate` and the `half_caught_within_budget` go / no-go check can go down. They go down most for dimensions whose scores tie at the threshold. With continuous scores, at most the rows that equal the threshold exactly drop out.
- The threshold value, the fitted weights, the anchors, the AUCs and the lift intervals don't change.
- Scorecards, gates, fingerprints and dimension verdicts don't change. Proof verdicts come from AUC lift, not from the threshold.

## Trade-offs

- Strict `>` can flag fewer PRs than the budget allows when the tie group sits at the top. For example, with 30% of PRs at riskiness 1, nothing is flagged. The budget is a ceiling ("at most 20% of PRs sent to review"), so under-flagging is the safe side. A tie can't be split without an arbitrary tie-break that would make the result depend on row order.
- The threshold is still picked on the middle split and applied to the newest split. On the test split the load can still exceed the budget when the score distribution shifts over time. That is the honest out-of-sample number, so it isn't clamped.

## Follow-ups

- `half_caught_within_budget` checks only the catch rate. It could also require `test_review_load <= review_budget` so a shifted test split can't pass it. This is left for a separate change because it changes a go / no-go definition in the validation plan.
