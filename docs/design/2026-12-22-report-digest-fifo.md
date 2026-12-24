# Hash the test report through one open descriptor

Date: 2026-12-22. Scope: `forge.crosscheck.digest` (used by `testrun.read_report` before
and after parsing a runner's report).

## Problem

The sandbox user owns the report directory, and code under test can still be running when
Forge reads the report (that is why `crosscheck.unchanged` exists). `digest` checked the
path with `lstat()` and then read it by name with `read_bytes()`. Between the two calls the
report could be swapped for:

- a named pipe: `read_bytes()` opens it and waits for a writer that never comes, so the
  sandboxed tests job hangs until the CI time limit instead of reporting
  `report-not-a-file`;
- a symlink: Forge hashes the file the link points at, not the report.

## Change

`digest` now opens the path once with `O_RDONLY | O_NOFOLLOW | O_NONBLOCK`, asks the open
descriptor what it is (`fstat`), and reads from that same descriptor in 64 KiB blocks.

- A pipe opens at once (no writer is waited for), `fstat` says it isn't a regular file, and
  the result is `report-not-a-file`.
- A link fails the open with `ELOOP`; a socket fails with `ENXIO`. Both are
  `report-not-a-file`, as an `lstat` check gave before.
- A missing report is still `(None, None)`; any other open or read error is still
  `report-unreadable`.
- A regular file hashes to the same SHA-256 as before.

Where a platform lacks `O_NOFOLLOW` or `O_NONBLOCK` (Windows), the flag is left out.

## What can move

Only runs whose report is swapped while Forge reads it. Such a run used to hang the tests
job, or carry the hash of another file; it now gets the `report-not-a-file` problem, which
leaves the run with no results ("the test run produced no results"). Compliance's handling
of that problem, scores, tiers and gates are unchanged. A report that stays a regular file
gives the same hash, problems and verdict as before.

## Trade-offs and limits

- `testrun.parse` still reads the report by name after `digest`. A swap during parsing can
  still hang the parser; `unchanged` (which now also uses the descriptor) only runs after
  it. Reading the bytes once and parsing those would close that window, but the parsers in
  `testrun.py` are being changed by open PRs (#84, #105), so it is left for a follow-up.
- `O_NOFOLLOW` covers the last path component only. A swapped report *directory* is not
  covered here.
- A huge regular file is still read whole. A size cap would be a separate decision.
- Two of the new tests swap the file inside `os.open`, so they assume `digest` opens the
  report with `os.open`. The test that swaps after a path check does not.
