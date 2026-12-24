# unittest classes not named `Test…`

## Problem

The code model's Python test finder (`codemodel._python_tests`) only looked inside classes
whose name starts with `Test`. pytest also collects every `unittest.TestCase` subclass,
whatever its name: `class AddCase(unittest.TestCase)` and `class BillingTests(TestCase)`
are both run (checked with pytest 9.1.1: `tests/x.py::AddCase::test_add` is collected and
reported with `classname="tests.x.AddCase" name="test_add"`).

So tests in such classes were invisible to everything that reads `Module.tests` for Python:

- `integrity.check_tests` (Compliance and the MCP `check_tests` tool): skipping, removing
  or emptying one of these tests gave no `test-skipped`, `test-removed`,
  `assertions-reduced` or `test-without-assertions` finding;
- trusted test evidence (`testrun.trusted_tests`, `testrun.tests_in`): such a test edited by
  the PR and now failing was charged as `test-failed` (block) instead of
  `test-expectation-changed` (review), because it was never in `edited_tests`;
- mutation evidence's `new_tests`.

## Change

- `codemodel.parse` passes a Python file's module through `_py_with_unittest_tests`. When
  the text mentions `TestCase`, it finds the module's classes not named `Test…` that
  subclass unittest's `TestCase` (`_py_unittest_classes`): a base whose last dotted part
  ends in `TestCase`, or another such class of the same module. Each class's tests are
  found by the same `_python_tests` as a `Test…` class (through a stand-in class named
  `Test`), so assertion counting and skip decorators on the class or method stay one rule.
- Code-model names stay qualified (`AddCase.test_add`), so two classes of one file with a
  `test_total` each stay two tests for the integrity checks.
- `TestCase.report_name` (new, default `""`) holds the name runners report when it differs:
  pytest's report and the coverage map drop a class that isn't `Test…`, so
  `AddCase.test_add` is reported as `test_add`. `testrun.trusted_tests`/`tests_in` and the
  integrity findings' `snippet` (which Compliance uses to match weakened tests against test
  evidence) use it. Without the snippet change, an edited unittest test that the PR
  weakened and that fails would have dropped from block to review.

`_python_tests` and `_python` are not edited: open PRs change both, and `_python_tests`
is complex enough (48) that touching it puts Complexity at review. The cost is a second
`ast.parse` of files whose text contains `TestCase`.

## Scores, gates and outputs that can move

Only for Python tests in unittest classes whose names don't start with `Test`:

- Compliance: new integrity findings (`test-skipped`, `test-removed`, `assertions-reduced`,
  `test-without-assertions`, `assertion-trivial`) and the `on_test_integrity` gate.
- Compliance with test evidence: an edited target-branch test that now fails becomes
  `test-expectation-changed` (review) instead of `test-failed` (block); a weakened one
  stays `test-failed` with the "weakened" message.
- Evidence JSON: `trusted_tests` and `edited_tests` gain these names; fingerprints change.
- MCP `check_tests` reports the new findings; mutation `new_tests` can include them.

## Limits

- A `TestCase` base imported from another module under another name
  (`from tests.base import BaseCase`) isn't followed; only module-level classes are read.
- With #201 merged, a `pytestmark` skip inside such a class isn't applied to its tests
  (#201 reads `Test…` classes); method and class skip decorators are.
- Evidence names don't carry the class, so same-named methods in two unittest classes share
  one evidence name; #105's scopes are the place to tell them apart.
