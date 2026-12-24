# Clear errors for `forge suite-mine --reviewed`

Status: **built** (bug fix). December 22, 2026.

No locked spec changes. No scores, dimensions or gate rules change: `suite-mine` builds
qualification suites and is not part of `forge score` or the merge gate.

## Problem

`suite_mine.load_reviewed` read the `--reviewed` JSON-lines file with
`str(json.loads(line)["pr"]).lstrip("#")`. On `main`:

- a row that isn't an object (`[2]`, `"7"`, `null`) raised `TypeError`, and an object without
  `"pr"` raised `KeyError`; invalid JSON raised `JSONDecodeError`; a missing or non-UTF-8 file
  raised `OSError`/`UnicodeDecodeError`. `forge suite-mine` caught none of them, so the user got
  a Python traceback and exit 1, with no file name or line number;
- a `"pr"` value that isn't a PR number was kept as garbage: `null` became `#None`, `true`
  became `#True`, `12.5` became `#12.5`, `""` and `"#"` became `#`. Those never match a PR, so
  a PR the file meant to mark as reviewed was rejected as "no human review comment" with no
  sign the file was wrong;
- `" #15 "` became `"# 15 "`, which also never matched.

## Change

- `suite_mine.ReviewedFileError(ValueError)`: new, in the same style as the
  `ReviewHistoryError` proposed in #152 (defined separately; nothing is shared with
  `review_history.py`). Its message names the file, and for a bad row `path:line`.
- `load_reviewed` raises it for an unreadable file, invalid JSON, a row that isn't an object
  with `"pr"`, and a `"pr"` that isn't a non-negative integer or a string of ASCII digits with
  optional leading `#` (surrounding whitespace is stripped). Booleans are rejected even though
  `bool` is an `int` in Python.
- `forge suite-mine` catches it before mining starts, prints `forge: <message>` and exits 2,
  like its existing `FileExistsError` path.

Valid files read exactly as before (`4`, `"9"`, `"#9"`, blank lines skipped).

## What can move

- `forge suite-mine --reviewed` with a bad file: exit 1 and a traceback become exit 2 and one
  line; files whose rows were silently kept as garbage now stop the command instead of
  producing a suite with those PRs rejected.
- Mined suites from valid files are unchanged. A file with padded strings (`" #15 "`) now
  matches PR #15, so such a suite can gain cases.

## Trade-offs

- Strict: one bad row stops the whole run rather than being skipped. Skipping would hide the
  same mistake the old garbage values hid.
- The error class is local to `suite_mine` rather than a shared Forge error type; #152 adds a
  sibling for review history, and a shared base could follow once both have merged.
