# Calibration's review budget must be a share of PRs

Status: **built**, December 24, 2026. A bug fix; no spec, score, gate or fingerprint changes.

## Problem

`forge calibrate --budget` and `forge proof-report --budget` take "the share of PRs sent to
review" (default `0.2`). Any float was accepted, and `calibrate._threshold` turns it into the
`1 - budget` quantile of the scores on the threshold split. A value that isn't a share
didn't fail; it produced a report that looked fine and said the wrong thing:

| `--budget` | Threshold | On `main` (600 synthetic rows from `tests/test_calibrate.py`) |
|---|---|---|
| `20` (meant as 20%) or `1.5` | lowest score | review load 100%, catch rate 100%, `half_caught_within_budget: yes`, header "review budget 2000%" |
| `0`, `-0.1` or `nan` | highest score | review load 0%, catch rate 0%, `half_caught_within_budget: no` |
| `0.2` | the 80th percentile | review load 22.5%, catch rate 80% |

`20` for 20% is an easy slip, and it turns the go / no-go check "half caught within budget"
into a yes by sending everything to review. `forge proof-report` passes the same value to
the calibration section of the published proof.

## Change

- `calibrate.check_budget(budget)` returns the budget if `0 < budget <= 1` and raises
  `ValueError` otherwise (NaN and infinities included). `calibrate.run`, and so
  `proof.build`, call it first.
- `calibrate.budget_arg` is the argparse type of `--budget` on both commands, so a bad value
  stops before any row is read or file written: `forge calibrate: error: argument --budget:
  review budget must be a share of PRs above 0 and at most 1 (0.2 for 20%), got 20`, exit 2.
  A value that isn't a number says `not a number: 'abc'` (argparse's own message was
  `invalid float value`).

## What could change

- `forge calibrate` and `forge proof-report` with a `--budget` outside `(0, 1]`: exit 2 with
  the message above instead of exit 0 and a misleading report. Nothing is written.
- Library callers of `calibrate.run` or `proof.build` with such a budget get `ValueError`.
- No score, gate, dimension, spec, fingerprint, scorecard or verdict changes. Calibration
  and proof output for any budget in `(0, 1]` is unchanged; `proof.yml` uses the default.

## Trade-offs and assumptions

- **Refuse, don't convert.** Reading `20` as 20% would guess; `1` is a valid share (all
  PRs), so `1` vs `1%` can't be told apart. Refusing names the expected form.
- **`1` is allowed.** A 100% budget is a share, if not a useful one: the threshold is the
  lowest score, and the report says "review budget 100%". `0` is refused: "send nothing to
  review" leaves no threshold to choose (on `main` the test split's `>=` comparison still
  flags the ties at the top score; open PR #144 makes it `>`, which flags nothing).
- Open PR #144 also edits `calibrate.py` (the threshold comparison); the hunks don't touch
  and `git merge-tree` reports no conflict either way.
- `--min-positives` takes any integer too (0 or negative fits on no positives). Left for a
  separate change; it doesn't make a report claim a budget it didn't keep.
