# Test evidence: a trusted test skipped at the head didn't run

Status: **built** (bug fix). December 22, 2026.

Nothing here changes a locked spec. The fix makes the code do what `spec/scoring/compliance.v2.md` already says.

## Problem

`compliance.v2`, *Test evidence*, says: "A trusted test that exists at both base and head but wasn't run costs `test_integrity` (20)." The trust model's table says the same: "A test that ran at the base didn't run at the head: 20, review (`on_test_integrity`)."

The code compared the tests that ran at the merge base (passed or failed, not skipped) with every name that had *any* result at the head, skipped included. So a test the PR's code made skip counted as run. Forge's test job runs the PR's code with the target branch's test files and runner config, so this is the one way left to switch a trusted test off without touching it:

- `pytest.importorskip("fast")`, and the PR deletes or renames `fast`;
- `@pytest.mark.skipif(not lib.HAS_FAST, ...)`, and the PR sets the flag to `False`;
- product code that raises `unittest.SkipTest` or calls `pytest.skip()` on some condition.

Reproduction on `main` (25101e9): a base where `tests/test_lib.py::test_fast` passes, and a PR that only deletes `fast.py`. The head run records `test_fast: skipped`; Compliance adds no finding, and the gate doesn't send the PR to review for it.

## Fix

In `compliance._test_findings`, a test counts as run at the head only if one of its results there isn't `skipped`. A test that ran at the base and has no such result is charged `test-not-run`, as before. The message says which case it is:

- `test X ran at the merge base but was skipped at the head` (new);
- `test X ran at the merge base but not at the head` (unchanged wording, no result at all).

Names are normalized (pytest parameters are dropped), so one name can have several results. If any of them ran at the head, the test still runs: a parametrized test with one case newly skipped isn't charged. That keeps the check free of noise, at the cost of missing a partial skip.

## What can change

- **Compliance score:** a PR whose code makes a trusted test skip now gets a `test-not-run` integrity finding, 20 points, under the integrity cap of 40 per language.
- **Compliance gate:** such a PR now goes to `on_test_integrity` (review by default).
- PRs with no test evidence, and tests skipped at both base and head, are unchanged.

## Trade-offs and assumptions

- A skip is treated as "didn't run" even when it is legitimate (the PR really removed an optional feature). That goes to review, where a person confirms it, which is what the spec asks for a test that stops running.
- A test that failed at the base and is skipped at the head is charged too: it ran at the base, and skipping it hides it.
- The new message wording is visible on the scorecard and in the verdict JSON; the finding code (`test-not-run`) and its penalty key are unchanged.

## Tests

`tests/test_tests_skipped_at_head.py`: one end-to-end case with real pytest (`importorskip` on a module the PR deletes) and five cases with hand-written evidence (skipped at both, passed then skipped, failed then skipped, no result at the head, a name that still runs once at the head). The three charging cases fail on `main`.
