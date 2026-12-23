# `forge calibrate` counts each PR once

Status: **built** (bug fix). December 23, 2026.

No locked spec changes. No dimension score, gate rule or scorecard changes. What changes is which rows `forge calibrate` fits on when the same PR appears in more than one input file.

## Problem

`forge calibrate` and `forge proof-report` take the same `backtest.jsonl` files ([proof-replay.md](../proof-replay.md), [publishing-proof.md](../publishing-proof.md) calls the report's calibration section "`forge calibrate` on the same rows"). They read them differently:

- `forge proof-report` reads them with `proof.load`, which keeps one row per (repo, PR), "so shards and reruns never double-count";
- `forge calibrate` read every line of every file, so a PR listed twice counted twice.

A PR lands in two files when a rerun's rows sit beside a partial file from a timed-out shard, or when a glob or a hand-typed list names a file twice. Every duplicate doubles that PR's weight in the fit, the review threshold and the test-split numbers, and it doubles the positive counts the 30-positive floor checks.

Reproduced on `main` (25101e9) with 600 rows, 45 positives, 26 of them in the oldest 60%:

| Command | Rows | Positives | Fitted |
|---|---|---|---|
| `forge calibrate a.jsonl` | 600 | 45 | no: 26 positives in the fit split, needs 30 |
| `forge calibrate a.jsonl a.jsonl` | 1,200 | 90 | **yes** |
| `forge proof-report a.jsonl a.jsonl` (calibration section) | 600 | 45 | no |

So naming the file twice got past the floor that exists to stop fits on too few positives, and the proposal disagreed with the report's own calibration section on the same files.

## Fix

`commands/calibrate.py` reads its rows with `proof.load`, the same reader `forge proof-report` uses: one row per (repo, sha), the first one seen kept, sorted by (repo, merge time, sha). `calibrate.run` then sorts by merge time as before.

The command, its options and its output files are unchanged. A pending change to `proof.load` (skipping a partly written last line) would apply to `forge calibrate` too, which is what "the same rows" means.

## What can move

- `calibration.json` / `calibration.md` from `forge calibrate` when the inputs repeat a (repo, PR): row and positive counts, the split, whether it fits at all, proposed anchors, weights and thresholds, and the test-split numbers. They now match the proof report's calibration section on the same files.
- With no repeated PRs, nothing changes, except the order of rows that tie on (merge time, sha) across repos, which needs the same commit in two repos merged in the same second.
- No dimension score, gate, scorecard or proof-report output changes.

## Trade-offs and assumptions

- **First row wins.** If two files hold different rows for the same PR (scored by different Forge versions), the first file's row is kept, as in `forge proof-report`. Merging or refusing conflicting rows would be a separate change to both commands.
- **Identity is (repo, sha).** The same commit in two repos (a fork pooled with upstream) stays two PRs, as in the report.
- `commands/calibrate.py` now imports `forge.proof`, which already imports `forge.calibrate`; no import cycle.

## Tests

`tests/test_calibrate_dedupe.py`, 4 cases. On `main`, 3 fail and 1 passes:

| Case | `main` | Fixed |
|---|---|---|
| File named twice stays under the floor (600 rows, not fitted) | fails (1,200 rows, fitted) | passes |
| Rerun beside a partial shard counts each PR once | fails (850 rows) | passes |
| Calibration equals the proof report's on the same files | fails | passes |
| Same sha in two repos is two PRs | passes | passes |

## Follow-ups

- `forge calibrate` and `forge proof-report` still print a traceback on a missing file or a malformed row; both should exit 2 with the file and line.
