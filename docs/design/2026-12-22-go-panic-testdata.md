# Go's no-panic rule skips fixtures the go tool never builds

Status: **built**. December 22, 2026. No locked spec changes.

## The bug

The default `go.no-panic-in-library` rule (`standards/go.yaml`) covers `internal/**` and `pkg/**` and excludes only `**/*_test.go`. `go help packages` says directories named `testdata`, and file or directory names starting with `.` or `_`, are ignored by the go tool. Those files are fixtures and scratch code: `go/analysis` test inputs (`pkg/lint/testdata/src/a/a.go`), golden files and old code parked in `_old/`. None of it is library code, and an analyzer that looks for `panic` needs a fixture that calls `panic`.

On `main`, a PR that adds `panic("x")` to `pkg/lint/testdata/src/a/a.go` got a new `go.no-panic-in-library` finding. The rule's severity is `error`, so the finding is in the `defect` tier: Compliance drops and the gate can block on a test fixture.

## The fix

`go.no-panic-in-library` now also excludes `**/testdata/**`, `**/.*`, `**/.*/**`, `**/_*` and `**/_*/**`. The Go standards version goes from 0.2.0 to 0.2.1.

## Trade-offs and assumptions

- **Globs, not module roots.** The go tool reads `.` and `_` relative to the module root. Rule globs are relative to the repo, so a module rooted in a `_`- or `.`-named directory under `internal/` or `pkg/` would lose this rule. No common layout does that, and a repo can override the rule.
- **Only this rule.** The other default Go rules use `go vet` codes or are disabled. Rust, Python, TypeScript and C++ rules have no `testdata` convention to match.
- **Repo overrides win.** A repo that overrides `go.no-panic-in-library` in `.forge/standards/go.yaml` replaces the whole rule, `exclude` included, so its own list still applies.

## What can move

Compliance for Go PRs that change files under `internal/` or `pkg/` in `testdata/`, or in `.`- or `_`-named files or directories: `go.no-panic-in-library` findings there disappear, so the score rises and a gate that blocked only on them passes. The hash of `forge:go` in each Go verdict's sources, and so its fingerprint, changes for every Go PR. No other rule, language, dimension or spec changes.

## Follow-ups

- The code-model dimensions (Breaks, Complexity, Reusability, Risk, Scope) still read Go `testdata` files as production code; changing that needs spec review.
- PR #112 makes the Go runner skip the same files for `gofmt`, `go build` and `go vet`.
