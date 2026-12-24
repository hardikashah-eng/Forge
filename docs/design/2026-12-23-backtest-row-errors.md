# Bad backtest rows: file and line, exit 2

## Problem

`forge calibrate` and `forge proof-report` read `backtest.jsonl` files. On `main`, a
missing file, a directory, a file that isn't UTF-8, or a line that isn't a backtest row
(bad JSON, a missing field, a row cut off by a killed replay) ends in a Python traceback
and exit 1. The traceback names neither the file nor the line, so with a glob like
`replays/*/backtest.jsonl` over dozens of shards there is no way to tell which one is bad.

## Change

A new command module, `src/forge/commands/backtest_rows.py`. Command modules run in name
order and `backtest_rows` sorts before `calibrate` and `proof`, so its `run` sees both
commands first. It calls their own `run` and, when that raises what a loader raises on a
bad input (`OSError`, pydantic's `ValidationError`, `UnicodeDecodeError`), it re-reads the
inputs in order with `first_unreadable` and prints the first bad one:

```text
forge: replays/a/backtest.jsonl:41: not a backtest row: Invalid JSON: EOF while parsing ...
forge: replays/b/backtest.jsonl: cannot read the rows: No such file or directory
```

and exits 2, as the commands already do for "no rows" or "no signal values". A cut-off last
line (no newline after it) also says the replay may have been interrupted. Lines are
counted from 1 and end at `\n`, as the writers end them; blank lines are skipped.

If every input reads, the error came from somewhere else (the fit, writing `--out`), and it
is raised unchanged: an input message never hides a real bug.

## Why a wrapper, not an edit to the loaders

Three open PRs edit the lines that read these rows: #136 changes `proof.load`, #157 makes
`forge calibrate` read through `proof.load`, and #144 edits `calibrate.py`. Wrapping the
commands touches none of their lines, merges cleanly with each and with all three, and
keeps working whichever loader the commands end up with. With #136 merged, a cut-off last
line no longer raises in `proof.load`, so nothing is reported for it; the wrapper only
speaks when the loader actually failed.

## Trade-offs

- The order dependency is implicit (module names). A test pins it: if `backtest_rows`
  stops sorting first, the test fails.
- On a failure the inputs are read twice. That happens only on the error path.
- On `main` (without #136) a title holding U+2028 makes `str.splitlines` split a valid
  row. Counting lines at `\n` finds nothing wrong there, so that error is raised unchanged.
  #136 fixes the split itself.

## What can change

Only the error path of these two commands: exit 2 and one `forge:` line instead of a
traceback and exit 1. Scores, gates, calibration and the proof report are unchanged. The
*Proof replay* workflow's report step still fails on a bad shard (non-zero either way), now
with the shard and line in the log.

## Not covered

`forge proof-coverage` (also reads rows, plus `plan.json`) and `forge replay`'s resume read
keep their current errors.
