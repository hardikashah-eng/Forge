# Test evidence: CTest names aren't given pytest's class prefix

Date: 2026-12-21. Status: proposed.

## Problem

Test evidence names each test the way `forge.codemodel` does, so the scorer can match a reported result with the tests the source defines (`edited_tests`, `trusted_tests`, `new_tests_not_run`). pytest's JUnit report puts the module and class in `classname` (`tests.test_grade.TestGrade`), so `_junit` turned a class-based test into `TestGrade.test_rounding`, the code model's spelling.

`_junit` read every JUnit report that way, not only pytest's. CTest's report sets `classname` to the test's own name (`Parser.TestEmpty` for `TEST(Parser, TestEmpty)` registered by `gtest_discover_tests`; `TestParser` for a plain `add_test(NAME TestParser …)`). Whenever the last dotted part started with `Test`, the name was doubled: `TestEmpty.Parser.TestEmpty`, `TestParser.TestParser`. The code model calls the first `Parser.TestEmpty`, so for C++:

- **A failing test the PR edited was blocked instead of reviewed.** compliance.v2 (*Test evidence*) sends a failing target-branch test that the PR edited to review (`test-expectation-changed`). The lookup in `head.edited_tests` missed the doubled name, so the finding was `test-failed`, which blocks.
- **New tests were listed as not run.** A GoogleTest test the PR added with a `Test…` name never matched its reported result, so the evidence note "N new test(s) didn't run" listed it.
- Findings and `forge tests run` output showed the doubled name.

Vitest's `classname` is the file path, whose last dotted part is the extension, so it wasn't hit in practice; the rule didn't belong to it either.

## Change

`_junit(path, pytest_classes=False)` in `src/forge/testrun.py` adds the class prefix only when `pytest_classes` is set, and `parse` sets it only for the `pytest` tool. CTest and Vitest names are kept as the runner wrote them. The redundant `isupper()` test is dropped (`startswith("Test")` implies it), matching the code model's own rule for test classes.

## Scores and outputs that can change

- **Compliance, C++ with CTest only.** A PR that edits a GoogleTest test whose name starts with `Test` and makes it fail goes from block (`test-failed`) to review (`test-expectation-changed`), as the spec says. Failure messages and snippets for such tests, and for plain CTest tests named `Test…`, show the single name.
- **Evidence notes.** New `Test…`-named GoogleTest tests that did run drop out of "new test(s) didn't run".
- **Evidence fingerprints.** Evidence recorded after this change for a CTest run with `Test…` names has a different fingerprint from evidence recorded before it for the same commits (names are part of the sealed results). Evidence already recorded still loads and scores exactly as before: the scorer reads the recorded names and `edited_tests`, it doesn't re-parse the report.
- pytest, Go, Rust, Jest and Vitest results are unchanged.

## Trade-offs and assumptions

- Assumes CTest's JUnit `classname` repeats the test name (CMake's `--output-junit` writes it that way). If a custom tool name ever maps to a JUnit report, it gets no class prefix; only `pytest` reports carry pytest's module-and-class `classname`.
- No spec under `spec/scoring/` changes: the spec already says how an edited failing test is treated; this makes the names match so that rule applies.

## Limits and follow-ups

- **Nested pytest classes.** `TestA.TestB.test_x` is still reported as `TestB.test_x`, while the code model says `TestA.TestB.test_x`. Fixing it here alone would desync open PR #50's coverage map (`covmap.name_of` mirrors the innermost-class rule and tests it), so it should be one change across both, after #50 merges.
- **Same test name in two files.** Results are keyed by the normalized name only (`test_parse` in two pytest files, `tests::parses` in two Rust modules), so a new failure can be hidden by a same-named test that already failed at the merge base. Keying by file needs the code model's names to carry the file too; not attempted here.

## Tests

`tests/test_testrun_junit_names.py`: a CTest report with `Test…` names (pass, fail, skipped), the pytest spelling kept (module-level, class-based, a `TestData` folder), CTest and Vitest given no prefix, and an end-to-end `_test_findings` check that an edited failing `TEST(Parser, TestEmpty)` is `test-expectation-changed`. Four of the five fail on `main`.
