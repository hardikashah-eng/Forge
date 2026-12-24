# Go packages that fail without a failing test

Status: **built** (bug fix). December 23, 2026.

No locked spec changes. `spec/scoring/compliance.v2.md` ("Test evidence") already says a test that fails at the head but not at the merge base costs `test_failure`; this change makes the Go reader report such failures instead of dropping them.

## Problem

`go test -json` reports a package that fails outside any test with a `fail` event that has no `Test` field:

- the package's test binary doesn't build (Go 1.24 and later add `FailedBuild`; older Go only prints `FAIL <pkg> [build failed]`);
- package setup fails (`[setup failed]`);
- the binary exits non-zero after its tests passed (`TestMain` calling `os.Exit(1)`, a leak check, a crash between tests).

`testrun._go` skipped every event without a `Test`, so such a package vanished from the results. Reproduced on `main` with Go 1.27 and a module holding one passing package, one that doesn't compile, one with no test files that doesn't compile, and one whose `TestMain` exits 1: the results held only the two passing tests.

What the gate made of it depended on the rest of the run:

- The exit status disagreed with the report (`exit-without-failure`), a check error, but only if no other test failed and the merge base didn't have the same problem; otherwise it was a note or nothing.
- Tests in the package that ran at the merge base became `test-not-run` (test integrity, review).
- Tests the PR added in a new package only became a note ("new tests didn't run").

So a PR that broke the build of a new Go package, or of a package without tests, could pass the tests gate when some test was already failing at the merge base (the exit status then agrees with the report) or the base already had a package failing outside a test.

Open PR #165 fixed the same gap for Jest test files that fail to load.

## Change

`_go` now returns each test's result (the old reader, renamed `_go_tests`) plus one failed result per package that failed without a failing test or subtest:

- **Name:** `package <import path>`. The import path comes from `go.mod`, not from the tree's location on disk, so the base and head runs name the package alike, and a package that fails at both is subtracted like any other pre-existing failure.
- **A package with a failing test** adds nothing: Go always fails the package then, and the failing test is already in the results.
- **A package that fails after all its tests passed** adds the package result, and its tests stay `passed`. The package failing is a real failure (the command exits non-zero), and no test explains it.
- **A run with no test results** stays empty, so a run where every package failed is still "the test run produced no results", a check that couldn't run, as before (the same rule #165 uses for Jest).

Only `fail` events are read; the existing per-test reader is unchanged.

## What can move

- **Compliance, Go only, with test evidence:** a package the PR broke is now a `test-failed` finding (`test_failure`, 25, defect, blocks on `on_test_failure`). Where `exit-without-failure` used to be the only signal, the run's status goes from incomplete (check error) to scored with a test failure; the gate blocks either way. Where it used to be a note or nothing (a test already failing at the base made the exit status agree, the base had the same exit problem, or every test in the package was new), the gate now blocks. `test-not-run` findings for the package's base tests are unchanged, so an existing package that stops building costs both.
- **Counts and lists:** the failed count in `forge tests` output and in the MCP test-evidence tool includes package results.
- **Evidence fingerprints:** new Go evidence with a failing package seals differently; stored evidence still loads (it's sealed over what it holds).
- **Unchanged:** mutation testing (package results never pass, so they never join an oracle), other languages, and runs with no Go package failure.

## Trade-offs and assumptions

- The finding's message reads "new test package … fails", because `compliance._failure` calls anything that didn't run at the base "new". Rewording it would touch Compliance's message logic; left as is.
- A package result is charged once per package, whatever caused it; the reason (build, setup, exit) is in the raw report, not the finding.
- Assumes `go test -json` puts `Package` on package-level events, as every Go release since `-json` was added does.

## Tests

`tests/test_testrun_go_package_failures.py`: 10 tests. 7 fail on `main` (both build-failure formats, a `TestMain` exit, skipped junk lines, the exit-status cross-check, Compliance charging a package the PR broke, and a real `go test` run, skipped without Go); 3 pass on `main` and guard what must not change (a failing test adds no package result, a run with no test results stays empty, a package broken at both trees isn't charged).
