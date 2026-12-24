# Go checks skip the files the go tool ignores

Status: **built**. December 22, 2026. No locked spec changes.

## The bug

`go help packages`: "Directory and file names that begin with "." or "_" are ignored by the go tool, as are directories named "testdata"." `go build ./...`, `go vet ./...` and `go fmt ./...` never look at those files. They hold fixtures: `go/analysis` test inputs (`testdata/src/a/a.go`), golden files, deliberately broken or unformatted samples, and scratch code.

Forge's Go runner turned every changed `.go` file into an explicit package path (`./testdata/src/a`) and ran `gofmt -l` on each file. Naming a directory makes `go build` build it, so a PR that only adds an analyzer fixture in the usual GOPATH layout got a new `compile-error` (`package b is not in std`) at 100 points: Compliance 0 and the gate blocked. An unformatted golden file was a new `format` finding.

## The fix

`forge.runners.go.ignored_by_go(root, path)` is true when:

- a directory in the repo-relative path is named `testdata`, or
- the file name, or a directory between the file and its nearest `go.mod`, starts with `.` or `_`.

`GoRunner.run` drops those files before it runs `gofmt`, `go build` or `go vet`, at both the base and the head. If nothing is left, no check runs and none fails to run, the same as a PR with no Go changes.

## Trade-offs and assumptions

- **Relative to the module root for `.` and `_`.** A module that lives in `_tools/` or `.ci/` is built from inside that directory, so its own files are still checked. `testdata` counts anywhere in the path, because a module inside `testdata` is itself a fixture.
- **Format too.** `gofmt -l` on a named file would format-check it, but `go fmt ./...` (what Go repos run) skips it, so Forge follows the go tool rather than gofmt.
- **Rules and test integrity are unchanged.** Forge's own rules (`rulecheck`) and the removed/skipped-test checks still see these files; a repo can exclude them per rule with `exclude`.

## What can move

Compliance for Go PRs that change files under `testdata/` or `.`/`_` paths: `compile-error`, go vet and `format` findings there disappear, so scores rise and gates that blocked only on them pass. A PR that changes only such files no longer reports "go is not installed" or "no go.mod above the changed files" check errors. No other language, dimension or spec changes.

## Follow-ups

- The code-model dimensions (Breaks, Complexity, Reusability, Risk, Scope) still score Go `testdata` files as production code, so an exported function removed from a fixture can read as a public API break. That needs its own change, with spec review.
- The default `go.no-panic-in-library` rule covers `pkg/**/testdata/**`; adding `**/testdata/**` to its `exclude` would match the go tool too.
