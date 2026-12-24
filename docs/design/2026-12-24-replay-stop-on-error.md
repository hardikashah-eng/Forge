# A parallel replay stops at the first error and keeps what it scored

December 24, 2026. Bug fix in `forge replay` (`src/forge/replay.py`).

## The bug

`forge replay --jobs N` (N > 1) submitted every PR of the plan to a process pool and read
the results with `as_completed` inside `with ProcessPoolExecutor(...)`. When one PR raised
(a fingerprint mismatch, the `ReproducibilityError` that should stop the replay, or Ctrl-C),
the exception left the `with` block, and the pool's exit waited for **every** queued PR to be
scored before the error reached the user. Their rows were never written, because the loop
that appends to `backtest.jsonl` had already been left.

So a mismatch on the first PR of a 3,000-PR replay ran the other 2,999 to the end (hours of
CI time in `proof.yml`, which runs with `--jobs "$(nproc)"`), then reported the mismatch,
and a rerun had to score all of them again. With one job the same error stopped at once.

Measured on main with real worker processes, 40 PRs, the first failing: 40 of 40 scored,
0 rows written. With the fix: 5 scored, 4 rows written (every PR that scored cleanly).

## The fix

`run` hands the parallel case to a private `_parallel`. On any exception it calls
`pool.shutdown(wait=True, cancel_futures=True)`: PRs not started are cancelled, the few that
are running (at most about one per worker) finish, and those that finished without an error
are appended to `backtest.jsonl` before the error is raised again. A rerun with the same
plan then resumes after them, as it already did for a one-job replay.

## What doesn't change

- Scores, gates, fingerprints and the rows of a replay that has no error.
- The one-job path, the plan, resuming and sharding.
- The exit code: `forge replay` still exits 1 on a mismatch, now sooner.

## Trade-offs and assumptions

- Rows that finished while the pool wound down are kept even though the replay as a whole
  stopped. Each row is scored `runs` times and checked on its own, so it is as good as a
  row written before the error; keeping it only saves work on the resume.
- The wait for the running PRs stays: killing worker processes mid-score could leave
  partial state behind and isn't needed to stop the replay.
- The tests use threads in place of processes so the scorer can be replaced and counted;
  `replay.run` drives both the same way.
