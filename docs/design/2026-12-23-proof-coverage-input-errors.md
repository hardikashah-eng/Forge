# `forge proof-coverage`: one-line input errors

Status: **built**, December 23, 2026. A bug fix; no spec, score or gate changes.

## Problem

`forge proof-coverage <root>` reads every `<root>/*/plan.json` and the `backtest.jsonl` beside it. On `main`, any input it couldn't read ended in a Python traceback (exit 1) that named neither the file nor what was wrong with it:

| Input | `main` |
|---|---|
| `plan.json` without `"repo"` or `"picks"` | `KeyError` |
| `plan.json` that is an array or a string | `TypeError` |
| `plan.json` that isn't valid JSON, or is empty | `JSONDecodeError` |
| `plan.json` that isn't UTF-8, or is a directory | `UnicodeDecodeError`, `IsADirectoryError` |
| `"picks"` that is a number or `null` | `TypeError` |
| a `backtest.jsonl` line that isn't a row, isn't UTF-8, or was cut off by a killed replay | pydantic `ValidationError`, `UnicodeDecodeError` |

Two inputs were worse than a traceback, because they looked like success (exit 0):

- a **root that doesn't exist** (a typo, or no artifacts downloaded) printed an empty table;
- a **`"repo"` that is a number** printed a row for it.

## Change

- `proof.coverage` checks each plan (readable, UTF-8, valid JSON, an object, `"repo"` a string, `"picks"` an array) and raises `proof.CoverageInputError` (a `ValueError`) naming the file and the field, or the line for invalid JSON. A row file that fails to load is scanned for its first bad line, and the error names `<file>:<line>`.
- A root that isn't a directory raises the same error.
- `forge proof-coverage` prints `forge: <message>` on stderr, nothing on stdout, and exits 2, the repo's convention for bad input.

Example: `forge: replays/s0/plan.json: missing field "repo"`.

## What could change

- `forge proof-coverage` exit code and stderr on bad input: traceback with exit 1 becomes one line with exit 2. In `proof.yml` the *Pool and report* step fails either way; it now says which artifact is bad.
- A missing root, or a non-string `"repo"`, now exits 2 instead of 0. Nothing is appended to `proof/proof.md` in that case.
- No score, gate, dimension, spec or report output for good input changes. A root that exists but holds no `plan.json` still prints an empty table and exits 0 (the existing `test_cli` relies on it).

## Trade-offs and assumptions

- The rows are still read by `proof.load`; the line scan runs only after it fails, so good input costs nothing extra. The scan splits lines at `\n` as the writers do; if `load` fails for a reason the scan doesn't see (for example `main`'s `splitlines` splitting a title at U+2028), the error still names the file, without a line.
- Open PR #136 makes `proof.load` skip a partly written last line (a killed replay). On `main` that line is reported here like any other bad line; after #136 merges it is skipped with a warning and its PR counts as not scored. The tests use a cut-off line in the middle of the file, which is an error either way. The hunks don't overlap and merge cleanly.
- Open PR #158 does the same for `forge calibrate` and `forge proof-report` by wrapping their `run`. `proof-coverage` reads plans as well as rows, so it is fixed in `proof.coverage` itself rather than added to that wrapper.
