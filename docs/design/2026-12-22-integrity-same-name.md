# Test integrity: a same-named test in another file is not a move

Status: **built** (bug fix). December 22, 2026.

No locked spec changes. `spec/scoring/compliance.v2.md` already says "a test that moved to another changed file is matched by name"; this fix makes "moved" mean that the test arrived there.

## Problem

`integrity.check_tests` paired each base test with a head test by `(path, name)`, and when that failed, by name alone: the first head test with that name in *any* changed test file. Python tests are named by function and class, so names like `test_parse` repeat across files.

When a PR removed `test_parse` from `tests/test_a.py` and also edited `tests/test_b.py`, which had its own `test_parse` all along:

- if `test_b.py`'s `test_parse` had as many assertions or more, **no finding at all**: the removal was invisible, and the Compliance gate stayed PASS;
- if it had fewer, the finding was `assertions-reduced` on `tests/test_b.py`, a test the PR didn't weaken, instead of `test-removed` on `tests/test_a.py`.

The same name-only check hid new empty tests: a new `test_other` with no assertions in `tests/test_c.py` was skipped because some other changed file already had a `test_other`.

## Fix

A base test missing from its own file is matched only to a same-named head test that **arrived** in another file (one that file didn't have at base). Each arrival stands in for at most one removed test, earliest file and line first. A head test counts as new unless its own `(path, name)` existed at base or it is a move's arrival.

## What can move

- **Compliance score and gate:** a PR that removes a test while editing another test file with a same-named test now gets `test-removed` (`test_integrity`, 20 points, defect tier) and the policy's `on_test_integrity` gate, where it got nothing or `test_weakened` (10 points). A new same-named test with no assertions now costs `test_without_assertions` (10 points).
- **Test evidence:** the weakened-test names passed to `_test_findings` come from the same findings; the names don't change, only which finding carries them.
- **MCP `check_tests`:** reports the same findings as the gate.
- Real moves (a test leaving one file and arriving in another) are still not removals.

## Trade-offs and assumptions

- A test moved into a file that already had a test of the same name is now reported as removed. Two same-named tests in one Python file shadow each other anyway, so this is stricter, not wrong.
- When two removed tests share a name and only one arrival exists, the earlier file's test is paired with it; the other is removed. The choice is deterministic, not a guess at intent.
- Only Python was exercised end to end here (the other languages' parsers need tree-sitter); the matching is language-neutral, so Go, Rust, TypeScript and C++ get the same pairing.
