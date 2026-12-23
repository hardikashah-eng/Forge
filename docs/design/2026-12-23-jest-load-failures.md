# Jest test files that fail to load count as failures

Status: **built**. December 23, 2026. A bug fix in trusted test evidence (`forge.testrun`); no locked spec changes.

## Problem

Jest's `--json` report lists each test file as a suite. A file that fails to load (a syntax error, a missing import) or whose `beforeAll`/`afterAll` throws has `status: "failed"` and no failing entry in `assertionResults` (for a load failure the list is empty). `testrun._jest` read only `assertionResults`, so that file's failure was not in the results at all.

The only trace left was the cross-check `exit-without-failure` (Jest exits 1, the report lists no failing test). That problem is charged only when the merge base doesn't have it too. So when the target branch already had one file that wouldn't load, a PR could add another broken test file, or break the loading of an existing one, and the gate saw only "also at the merge base" notes. Reproduced on `main`: a base with one broken file and a head with that file plus a new broken one gives no finding and no check error.

pytest doesn't have this gap: its JUnit report lists a module that fails to collect as a test case with an `<error>`, which `_junit` reads as a failed result.

## Change

`read_report` adds one failed result per Jest file whose suite failed with no failing test, named by the file's path inside the tree the run used (`run_tree` now passes that tree as `root`). Base and head use different trees, so the path inside the tree is what lets a file that was already broken at the base be subtracted, as a pre-existing failure is.

These results are added only when some test in the run produced a result. A run where every file failed still has no results, so it stays a check that couldn't run (`on_check_error`), as compliance.v2 says for "No results"; its error now names the files.

## What can move

- **Compliance findings and gate.** A Jest file that newly fails without a failing test is a `test-failed` finding (25, defect, `on_test_failure`) named by its path, where before it was the cross-check error `exit-without-failure` (`on_check_error`, language status `incomplete`), or nothing when the base had the same cross-check problem. With the default policy both are `block`, so the gate level changes only in the base-already-broken case (pass becomes block) or under a policy that sets the two gates differently. The Compliance score drops by `test_failure` where the finding is new.
- **Cross-check.** A run whose only reason for exiting 1 was such a file no longer reports `exit-without-failure`.
- **Outputs.** `forge tests run` counts, the MCP `failed` list and the scorecard's test counts include these file results.
- **Not changed:** pytest, Go, Cargo, Vitest and CTest parsing; `covmap` and `mutation` (Python only); evidence fingerprints of runs without such files.

## Trade-offs and assumptions

- The file result's name is a path, not a test name, so the finding reads "new test src/a.test.ts fails" even when the file existed at the base. pytest's collection errors read the same way.
- A file whose suite failed for a reason other than loading or hooks, with no failing test, is also counted. Jest sets a suite's status to `failed` only when it has a failure message, so that is still a real failure.
- A file path outside `root` (or with no `root`) keeps the absolute path Jest reported. Base and head names then differ, so a pre-existing failure would be charged again. `run_tree` always passes the tree.
- The report is read a second time for this; the existing `report-changed` check still runs after both reads.

## Follow-ups

- `go test -json` has the same gap: a package that fails to build emits a package-level `fail` event with no `Test`, which `_go` skips.
- pytest's errored module counts as a result, so a pytest run where every module fails to collect has results and is judged as failures, not as "no results". Aligning it with this rule is a separate decision.
- Open PR #105 (test name scopes) adds a `scope` to results; once both merge, the file results could carry the file as their scope.
