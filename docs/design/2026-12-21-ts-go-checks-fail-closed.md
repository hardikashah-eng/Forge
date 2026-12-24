# TypeScript and Go checks that can't run fail closed

Status: **built** (bug fix). December 21, 2026.

Nothing here changes a locked spec. The Compliance spec already says a required check that could not run is gated by the policy's `on_check_error` (block by default); this makes the TypeScript and Go runners report that case instead of hiding it. It is the same fix as the Python lint one (`2026-12-21-ruff-lint-fail-closed.md`), for the four checks that design record lists as follow-ups.

## Problem

Four checks read a tool's output without asking whether the tool actually ran:

| Check | Cause | Exit | Was read as |
|---|---|---|---|
| ESLint (`lint`) | A rule the standards name that the pinned plugins don't have, or any other config error | 2, empty stdout | lint ran, no findings |
| tsc (`typecheck`) | No inputs (`TS18003`), a bad path (`TS5058`), a Node crash | 1 or 2, no file diagnostics | type check ran, no findings |
| tsc (`typecheck`) | An option tsc rejects in `tsconfig.json` (`TS5069`): tsc then skips type checking every file | 2, one diagnostic in `tsconfig.json` | type check ran, one config finding (old at the base, so not new) |
| Prettier (`format`) | An invalid `.prettierrc.json` (exits **1**, like unformatted files, with only `[error]` lines), or a file it can't parse (exit 2) | 1 or 2 | format ran, no findings |
| go vet (`lint`) | A bad `GOFLAGS`, a `go.mod` asking for a newer Go, a bad flag | 1 or 2, no diagnostics | lint ran, no findings |

Each case recorded the check in `checks_run`, base and head both had zero findings from it, nothing was new, and Compliance passed: a silent pass of a check the trusted standards require. The ESLint case is reachable by an ordinary edit to the reviewed standards (a rule renamed in a newer typescript-eslint) and then holds for every PR. The `tsconfig.json` case is reachable from the PR itself.

These were reproduced with the real tools (ESLint 10.1, tsc 6.0, Prettier 3.8, Go 1.27) before writing the fix: an unknown ESLint rule and a missing config file, `TS18003`, `TS5058` and `TS5069`, an invalid Prettier config and a file it can't parse, and vet with a bad `GOFLAGS` and a bad flag. The Node crash and the `go.mod` version case are inferred from the exit-code contracts, not reproduced.

## Goal

A tool run that didn't check the files is recorded in `checks_failed_to_run` with the tool's own message, so Compliance marks the language incomplete and gates it with `on_check_error`. Runs that did check behave exactly as before.

## Design

What each tool's exit code means, from its documentation:

- **ESLint** ([CLI reference, Exit codes](https://eslint.org/docs/latest/use/command-line-interface#exit-codes)): 0 no lint errors, 1 at least one lint error, 2 "Linting was unsuccessful due to a configuration problem or an internal error". Forge doesn't pass `--max-warnings`.
- **Prettier** ([CLI, Exit codes](https://prettier.io/docs/en/cli#exit-codes)): 0 everything formatted, 1 something wasn't formatted, 2 something's wrong with Prettier.
- **go vet** ([cmd/vet](https://pkg.go.dev/cmd/vet)): "Vet's exit code is non-zero for erroneous invocation of the tool or if a problem was reported, and 0 otherwise."
- **tsc**: the TypeScript handbook ([compiler options](https://www.typescriptlang.org/docs/handbook/compiler-options.html)) doesn't document exit codes. The compiler's public API does: `ts.ExitStatus` in `typescript.d.ts` is `Success = 0`, `DiagnosticsPresent_OutputsSkipped = 1`, `DiagnosticsPresent_OutputsGenerated = 2`, `InvalidProject_OutputsSkipped = 3`, `ProjectReferenceCycle_OutputsSkipped = 4`.

The rules, all in `src/forge/runners/typescript.py` and `src/forge/runners/go.py`:

- **ESLint:** parse only on exit 0 or 1, and only a JSON list (exit 1 must come with a report). Otherwise the check failed, with ESLint's stderr or `eslint exited N`.
- **tsc:** exit 0 ran. Exit 1 or 2 ran only if tsc reported at least one diagnostic and no project-level error. A project-level error is one with no file position, or one located in a `.json` config file: with either, tsc may skip type checking the files. Any other exit failed. One exception keeps the spec's dependency rule: a type library tsc can't find (`TS2688`, also in `_MISSING`) is a `dependency-missing` finding, gated by `on_dependency_gap` like any unresolved import, not a check error.
- **Prettier:** exit 0 ran. Exit 1 ran only if it named at least one unformatted file and printed no `[error]` line. Anything else failed, with the `[error]` lines.
- **go vet:** exit 0 ran. A non-zero exit ran if vet reported diagnostics (the docs say a reported problem exits non-zero; `-json` in practice exits 0) or if its output names an error at a position in a `.go` file (the package doesn't build, or imports a module that can't be found). Those are the type check's findings (`build_failure`, or a dependency gap), so vet's lint isn't also marked failed for them. Any other non-zero exit failed, with vet's output or `go vet exited N`.

When several TypeScript projects or Go modules fail the same check, their reasons are joined (capped at 500 characters, as everywhere else) instead of the last one replacing the first.

## Alternatives

- **Accept any exit that came with parseable output.** Rejected: ESLint and Prettier can exit abnormally after printing something parseable, and an invalid Prettier config exits 1, the same code as "files need formatting".
- **Fail vet on any non-zero exit.** Rejected: a module Forge can't download makes vet exit 1, and the spec treats a missing dependency as a gap that passes by default (`on_dependency_gap`). Failing vet there would turn every repo with a private module into a blocked repo.
- **Treat every error in `tsconfig.json` as a finding, as before.** Rejected: an option error there (`TS5069`) means tsc type checked nothing, so the finding hid a check that didn't run.
- **Classify tsc errors by code** (config parsing vs. options). Rejected: tsc's output doesn't say which list a diagnostic came from, and a code list would drift with TypeScript versions.

## Testing

`tests/test_ts_go_checks_fail_closed.py` (new), with fake tool results, so no Node or Go toolchain is needed: each failure shape above lands in `checks_failed_to_run`; clean runs, real tsc/ESLint/Prettier/vet findings and vet on code that doesn't build behave as before; reasons from two Go modules are kept; end to end, an ESLint config error and a vet that can't start make the Compliance verdict `incomplete` and `block`. 24 of the 34 tests fail on `main`; the other 10 pin down behavior that must not change.

The new code was also run against the real tools on the cases in the table.

## Risks

- A repo whose gate has been passing with a broken ESLint rule list, `tsconfig.json`, Prettier config or Go setup starts blocking (or reviewing, per `on_check_error`) every PR in that language until it's fixed. That is the intended outcome; the incomplete-evidence line carries the tool's message.
- Base runs count too (`checks_failed_to_run` merges base and head). A PR that fixes a TypeScript file Prettier can't parse at the base, or a broken `tsconfig.json` at the base, is blocked by the base run. The Python runner already behaves this way for `ruff format`.
- A harmless unknown option in `tsconfig.json` (`TS5023`, after which tsc still type checks) now fails the check too, because tsc's output can't tell it from an option that stops type checking.

## Trade-offs and assumptions

- Assumes the documented exit codes above. ESLint, Prettier and vet were checked against current releases (ESLint 10.1, Prettier 3.8, Go 1.27); the pins are ESLint 9.39, Prettier 3.10, Go 1.24, whose documented codes are the same. tsc was checked against 6.0 (exits 2 with `--noEmit` when it reports errors); 5.9 may exit 1, and both are accepted.
- A missing type library makes tsc skip type checking, yet it stays a dependency gap (pass by default) rather than a check error, to keep the spec's single rule for missing dependencies.
- When vet can't analyze a package because the package doesn't build, lint still counts as run; the build failure is reported by the type check. If a repo's standards drop `typecheck` but keep `lint`, that case passes silently, as before.

## Follow-ups

- go vet `-json` reports an analyzer that failed as `{"error": "..."}` in place of its diagnostics; the parser skips it. That analyzer didn't run and should be a check error.
- `PythonRunner._format` accepts exit 1 with empty output (also from the ruff design record).
- Rust and C++ runners weren't audited here.
