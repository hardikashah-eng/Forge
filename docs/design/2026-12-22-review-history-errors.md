# Review-history files: a bad row is a clear error, not a traceback

## Problem

`forge outcomes --review-history FILE` and `forge replay --review-history FILE` read the file
from `forge review-history` with `review_history.load`. On `main`, one malformed row (cut-off
JSON, a row that isn't an object such as `[2]`, a missing field, a field of the wrong type)
makes `json.loads` or `Review.model_validate` raise. Neither command catches it, so the user
gets a Python traceback and exit 1, and pydantic's multi-line report doesn't say which line of
the file is wrong. A missing file gives a `FileNotFoundError` traceback the same way.

Why nothing caught it: `json.JSONDecodeError` and pydantic v2's `ValidationError` are both
`ValueError` subclasses, but no handler catches `ValueError` there. `forge replay` catches only
`backtest.ReproducibilityError` and `replay.PlanMismatch` (both `RuntimeError`), and
`forge outcomes` catches nothing. (`forge backtest` takes no `--review-history`, so it isn't
affected.)

## Change

- `review_history.ReviewHistoryError(ValueError)`: new. `load` raises it with
  `<file>:<line>: not a review-history row (<reason>)` for a bad row, where the reason is
  one line (pydantic's first error as `field: message`, or the JSON error), and
  `<file>: cannot read the review history: ...` for a file it can't read. Line numbers count
  blank lines, so they match an editor.
- `forge outcomes` and `forge replay` catch it, print `forge: <message>` and exit 2 (the
  code both already use for bad input).

Valid files load exactly as before. It stays a `ValueError`, so a caller that caught
`ValueError` still does.

## What can move

No score, dimension, gate, label or report changes for a file that loads today. Only runs that
crashed on a bad or missing file change: they now exit 2 with a one-line message instead of a
traceback and exit 1.

## Not in this change

`ci_history.load` (the `--ci-history` file of `forge outcomes`) and `suite_mine.load_reviewed`
have the same shape of bug (a row without `"sha"` / `"pr"` raises `KeyError`). They are left
for separate PRs; an open PR edits `ci_history.py`.
