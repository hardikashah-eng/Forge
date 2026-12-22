# Test evidence: same-named tests in different files are different tests

Status: **built** (bug fix). December 22, 2026.

Nothing here changes a locked spec. compliance.v2 already says "a test that fails at the head but not at the merge base costs `test_failure`"; Forge was comparing names, not tests.

## Problem

Test runners name tests without their file. pytest's JUnit report has `classname="tests.test_a" name="test_parse"`, and `testrun._junit` kept only `name`. Go's reader dropped the package, Cargo's kept only the last `::` segment, Jest's dropped the test file. So `tests/test_a.py::test_parse` and `tests/test_b.py::test_parse` were both `test_parse`.

`compliance._test_findings` charged a failure as new only if its name wasn't among the base's failures. With one `test_parse` already failing on the target branch, a PR that broke the other `test_parse` got no `test-failed` finding: no 25-point charge, no `on_test_failure` block.

Reproduced on `main` with real pytest runs (`forge tests run`'s `collect`): base has `tests/test_a.py::test_parse` failing and `tests/test_b.py::test_parse` passing; the head breaks the function the second one checks. Head results: both `test_parse` failed. Compliance's new findings: none.

## Change

- `testrun.TestOutcome` gains `scope: str | None`, where the runner says the test lives, and a `key` property, `(scope or "", name)`. `name` is unchanged, so everything that matches names against the code model (trusted tests, edited tests, weakened tests, coverage maps, mutation) works as before.
- Each reader fills it in:
  - JUnit (pytest, vitest, ctest): the `classname` attribute, else `file`.
  - Go: the package.
  - Cargo: the test binary from its `Running` line (an old cargo's hashed path loses its hash) plus the module path before the test name.
  - Jest: the suite's file relative to the tree the run used. Jest reports absolute paths and the base and head runs use different trees, so the path is made relative to `<language>-<base|head>-tree` beside the report directory. A file outside it gets no scope.
- `Evidence.seal` leaves a `None` scope out of the fingerprint, so evidence written before this change still loads. A scope that is set is sealed.
- `_test_findings` keys the base's failures by `key`: a head failure is new unless the same test (scope and name) failed at the base. The list of failing names it reports is still bare names.

## Scores and gates that can move

- **Compliance**, with test evidence: a PR that breaks a test whose name matches a test already failing at the merge base now gets `test-failed` (25 points, defect) and blocks on `on_test_failure`. Nothing that passed before is newly charged unless one of those tests broke.
- The evidence file now carries `scope` on each result, and its fingerprint covers it.
- No other dimension reads test results by scope.

## Trade-offs and assumptions

- The scope is whatever the runner reports, compared only between the base and head runs of one evidence file, which the same Forge and runner produce. It isn't a path Forge checks.
- When both same-named tests newly fail, Compliance still reports one `test-failed` for the name (as before), so the charge is 25, not 50. The gate blocks either way.
- Jest scopes depend on the tree and report directory names in `collect`. If those change, Jest results lose their scope and compare by name, as before.

## Limits and follow-ups

- **Tests that stop running.** `test-not-run` still compares names, so a removed `test_parse` is hidden by a same-named test in another file. Open PR #104 rewrites those lines; keying them by scope is a follow-up once it merges, to avoid a conflict that would compare scoped keys with bare names.
- **Parameters.** `normalize` drops pytest parameters, so `test_x[1]` failing at the base still hides `test_x[2]` failing at the head. Keying on the raw name would fix it; left out to keep this change to scopes.
- `mutation`, `covmap` and the MCP server's test summary still work by name; none of them compares base and head.
