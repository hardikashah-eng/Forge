# detect-drift: an `--out` that can't be written exits 2, not 1

December 24, 2026.

## Problem

`forge detect-drift` writes its proposal with `out.parent.mkdir(...)` and `out.write_text(...)`
and handled no error from either. Reproduced on `main` with a reviewed profile that has drift:

- `--out <file>/proposal.yaml` (a path under a regular file): `FileExistsError` traceback.
- `--out <dir>` (a path that names a directory): `IsADirectoryError` traceback.

An uncaught exception makes Python exit 1. With `--fail-on-drift`, exit 1 is the documented
"there is a proposal to review" signal for a scheduled job (see [drift.md](../drift.md)). So a
misconfigured job looked like a drift finding, and the proposal it points the reviewer to was
never written.

## Change

`_write` in `src/forge/commands/drift.py` wraps the `mkdir` and the write in
`try/except OSError` and prints `forge: <error>` (the error names the path) and returns 2: the
pattern sibling commands already use (`propose-demotions`, `mutate --coverage-map`). The drift
report is still printed first, as before.

## What could change

- `forge detect-drift` exit code and stderr when the proposal can't be written: 2 and one line,
  instead of a traceback and 1. Nothing else: the report, the proposal's content, the live-profile
  refusal, `--out -`, and the MCP `detect_drift` tool (which never writes a file) are unchanged.
- No score, dimension, gate or policy reads this command.

## Trade-offs and assumptions

- The path is not checked before the history scan, so a bad `--out` still costs one scan. The
  scan is seconds to minutes, not a test run, and checking first would need the shared
  `forge.outfile` helper that open PR #154 adds; this change doesn't stack on it.
- Only `detect-drift` is changed. `propose-profile` has the same bare write, but open PR #161
  edits the lines next to it; `coverage-map` and `mutate` are covered by #154.
- Tests run as root here, so a permission-denied case isn't tested; it raises `PermissionError`,
  an `OSError`, and takes the same path.
