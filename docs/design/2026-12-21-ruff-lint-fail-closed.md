# Ruff lint that can't run fails closed

Status: **built** (bug fix). December 21, 2026.

Nothing here changes a locked spec. The Compliance spec already says a required check that could not run is gated by the policy's `on_check_error` (block by default); this makes the Python lint check report that case instead of hiding it.

## Problem

`PythonRunner._lint` runs `ruff check --exit-zero --output-format json` and parsed `proc.stdout or "[]"` without looking at the exit code. With `--exit-zero` ruff exits 0 whatever it finds, so any other exit means it did not lint:

| Cause | Exit | stdout | Was read as |
|---|---|---|---|
| A `select` code the pinned ruff doesn't know (a typo, or a rule from a newer ruff) | 2 | empty | lint ran, no findings |
| An unknown code in `per_file_ignores` | 2 | empty | lint ran, no findings |
| No `ruff` module in the gate's interpreter | 1 | empty | lint ran, no findings |

In each case `"lint"` was recorded in `checks_run`, head and base both had zero lint findings, no lint finding was ever new, and Compliance passed. That is a silent pass of a check the trusted standards require: the fail-open the trust model promises not to have. The first two are reachable by an ordinary edit to the reviewed standards (for example a ruff upgrade that renames a rule) and then hold for every PR until someone notices; the toolchain pin doesn't catch them because the right ruff version did run. The missing-module case is caught only when the standards pin ruff.

Format (`returncode in (0, 1)`) and typecheck (`returncode not in (0, 1)`) already check the exit code; lint was the odd one out.

## Goal

A ruff lint run that didn't complete is recorded in `checks_failed_to_run["lint"]` with ruff's own message, so Compliance marks the language incomplete and gates it with `on_check_error`.

## Design

In `_lint`, parse the output only when ruff exited 0; otherwise, or when the output isn't a JSON list, record the failure with ruff's stderr (or stdout), falling back to `ruff exited N` when it said nothing. No other file changes.

## Alternatives

- **Drop `--exit-zero` and accept exit 0 or 1**, like format. Rejected: exit 1 is also what `python -m ruff` returns when the module is missing, so it would keep that hole open.
- **Treat empty stdout as a failure.** Rejected: ruff prints `[]` on a clean run, but relying on output shape instead of the documented exit code is fragile.
- **Fix every runner in one change.** Deferred: ESLint, tsc, prettier and `go vet` have the same pattern (see follow-ups), but each needs its own tool's exit-code contract and tests; one small fix per PR keeps review and conflicts small.

## Testing

`tests/test_ruff_lint_fail_closed.py` (new): exits 2 and 1 with ruff's real messages, exit 2 with parseable output and exit 2 with nothing said all land in `checks_failed_to_run`; a clean exit 0 still counts as run; end to end, an unknown selector makes the Compliance verdict `incomplete` and `block`. Six of the seven tests fail on `main`.

Full suite: in an environment without a `ruff` module for `python -m ruff`, two existing tests (`test_pr_code_is_never_imported_by_the_tools`, `test_honest_evidence_has_no_problems_and_a_stable_fingerprint`) passed on `main` only because of this bug (lint "ran" with no ruff at all) and now fail honestly. With ruff available to the tools' interpreter both pass, and the failure set matches `main` exactly.

## Risks

- A repo whose gate has been passing with a broken lint configuration starts blocking (or reviewing, per `on_check_error`) every Python PR until the standards are fixed. That is the intended outcome, but it will look like a sudden change; the incomplete-evidence line names ruff's message so the fix is obvious.
- Base runs count too (`checks_failed_to_run` merges base and head), as for the other checks.

## Trade-offs and assumptions

- Assumes ruff's documented exit codes: 0 with `--exit-zero` whatever it finds, 2 on abnormal termination. Checked against ruff 0.16.9 (the pinned version).
- The failure reason is truncated to 500 characters, as for format and typecheck.

## Follow-ups

- Same fail-open in `runners/typescript.py`: `_eslint` parses `proc.stdout or "[]"` without the exit code (ESLint exits 2 on a config error), and `_tsc`, `_prettier` record their check as run whatever happens; `runners/go.py` `_vet` too.
- `PythonRunner._format` accepts exit 1 with empty output, which is also what a missing ruff module returns; only a ruff pin in the standards catches it.
