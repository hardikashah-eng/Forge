# Test evidence names tests in nested pytest classes by their whole class path

December 24, 2026. Bug fix; no locked spec changes.

## Problem

Test evidence and the code model must spell a test the same way: Compliance compares the
names in a run's results with names from the code model (`edited_tests`, weakened tests,
`new_tests_not_run`), and mutation testing does the same for new tests.

The code model names a test in nested pytest classes after every enclosing `Test` class:
`TestOuter.TestInner.test_add`. pytest's JUnit report writes
`classname="tests.test_lib.TestOuter.TestInner" name="test_add"`, and `testrun._junit`
kept only the last part of the classname, so the result was named `TestInner.test_add`.
`covmap.name_of` did the same with node ids. The two spellings never matched, so:

- a target-branch test in a nested class that the PR edited and that now fails was charged
  as `test-failed` (25 points, `on_test_failure`, block by default) instead of
  `test-expectation-changed` (20 points, `on_test_integrity`, review);
- a new test in a nested class that ran was listed as "new test(s) didn't run";
- mutation evidence left new nested-class tests out of `new_tests`.

## Change

- `testrun._junit` still reads the last part of the classname as a class whenever it
  starts with `Test`, exactly as before. It now also puts the enclosing `Test…` classes in
  front, outermost first (new private helper `testrun._enclosing_classes`), never taking
  the first part, which is the module. Results without nesting are named as before.
- `covmap.name_of` takes every trailing `Test…` part between the file and the test name,
  so coverage-map names stay equal to test-evidence names.

## What each runner writes

| Runner | Report | Affected |
|---|---|---|
| pytest | JUnit; classname is the dotted module path, then each class | yes: the only case with nested classes |
| vitest | JUnit; classname is the test file path | no (no part starts with `Test` after a `.`) |
| ctest | JUnit; classname is the test name | unchanged: a classname with one `Test…` part is read as before, and a first part is never an enclosing class |
| go test, cargo, jest | their own formats, not JUnit | no |

## Trade-offs and assumptions

- A module whose own name starts with `Test` (only collected with a custom
  `python_files`) and sits below a package (`pkg.TestMod.TestOuter`) would be read as a
  class. The default pytest file patterns never collect such a module.
- unittest-style classes whose name doesn't start with `Test` stay unnamed in both the
  report and the code model, as before.
- Evidence written before this change still loads (the format is unchanged); only names of
  nested-class tests differ in new evidence.
