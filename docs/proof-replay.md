# The proof replay

Reverted or regression-linked PRs are rare: 128 in 39,282 merged PRs across 11 public repos in
the December 19 pilot (0.33%). Scoring every PR to find enough of them would take days, so the
replay that produces Forge's published numbers scores **every labelled PR plus a weighted
sample of the rest**, can stop and resume, and runs PRs in parallel.

```sh
forge replay <clone> --controls-per-positive 10 --jobs 8 --out proof/<repo>
forge calibrate proof/*/backtest.jsonl --out proof/calibration
```

## Case-control sample

`forge replay` scores (with `--controls-per-positive N`, default 10):

- every uncensored code PR labelled L1 (reverted) or L2 (regression-linked), weight 1;
- N × (that count) other code PRs, sampled at random with `--seed` (default 20261219) and
  spread over merge years in proportion to how many PRs each year has.

Each sampled PR carries a **weight**: the eligible PRs in its year divided by the number
sampled. Every rate in the report is weighted, so it stands for the full history: catch rate,
review load, precision, PRs reviewed per catch, the "flag the largest PRs" and "most-churned"
baselines, AUC per dimension and the Risk deciles. `forge calibrate` uses the same weights in
the fit, the review threshold and the test-split evaluation. AUC needs no correction for
sampling within a year; the weights correct for years being sampled at different rates.

With `--controls-per-positive 0` it scores the newest `--count` PRs, each weight 1, like `forge backtest` but resumable and parallel.

## Resuming

Each scored PR is appended to `backtest.jsonl` as soon as it's done. `plan.json` records which
PRs the replay covers (and the seed); rerunning the same command skips PRs already in the file
and finishes the rest. A rerun with a different plan into the same directory is refused rather
than mixed. The fingerprint check is unchanged: every PR is scored `--runs` times and any
mismatch stops the replay.

## Parallel workers

`--jobs N` scores N PRs at a time in separate processes. Rows are the same as with one worker;
only the order they are appended in differs, and the final files are written in plan order.

`--shard I/N` scores every N-th PR of the plan starting at I, so a CI matrix can split one
repo's replay across machines; each shard writes its own directory with the same `plan.json`.
Shards count from 0 (`0/3`, `1/3`, `2/3`); an I outside 0 to N-1, or an N below 1, is refused
before anything is cloned or planned.

## Pooling repos

Each row records its repository (`--name`, default the clone's directory name), and
`forge calibrate` takes any number of `backtest.jsonl` files, so repos are pooled for
calibration as [validation-plan.md](validation-plan.md) requires.
