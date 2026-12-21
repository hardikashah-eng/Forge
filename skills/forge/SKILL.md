---
name: forge
description: Score a change with Forge before opening or updating a pull request, and fix what it finds. Use when finishing a coding task in a repo that uses Forge, when a Forge scorecard on a PR is low or blocked, or when asked to check test integrity, compliance or PR risk.
---

# Forge: score the change the way CI will

Forge gives every PR the same scorecard no matter which agent wrote it. The CI gate reads its rules from the target branch, so the only way to a better score is a better change.

## Before opening or updating a PR

1. **Tests first (fast, no tools):** call `check_tests` with `repo_path`, `base` (the target branch, e.g. `origin/main`) and `head`.
   - Any `test_integrity` finding (removed, skipped, fewer assertions, trivial assertion, new test that asserts nothing): restore or strengthen the test. Don't keep a weaker test to get green.
   - Any `test_bypass` finding (CI test command removed or made to ignore failure, test filters, runner exclusions, Go build tags on `_test.go`, lowered coverage): undo it. If the change is genuinely intended, keep it only with a `Forge-Test-Change: <reason>` trailer in the commit message, and tell the user; it will still go to human review.
2. **Full scorecard:** call `score_pr`. Read the `markdown`; it's what will be posted on the PR.
3. **Low or blocked dimensions:** call `explain_score` for each one and fix the items it lists (findings, oversized scope, duplicated code, complexity). Don't add comments, padding or unrelated tidying to move a number: the formulas are locked (`get_formula`) and reward smaller, cleaner changes.
4. Repeat 1–3 until the gate is PASS, or until what's left needs a human decision; then say so in the PR description.

## Things to know

- Languages: Python, Go, Rust, TypeScript, C/C++ (`list_languages`). Standards and rules per language: `list_standards`; rules Forge can't check automatically are listed as `rules_not_enforced` for the reviewer.
- Rust type check and lint compile the crate, which runs its build scripts and proc-macros. Only pass `allow_exec: true` where running this repo's code is safe. Without it, Rust is reported as needing a sandbox run, not as passing.
- "Incomplete evidence" (a tool missing or at the wrong version, a check that couldn't run) is never a pass. Report it; don't try to work around it.
- Linked PRs across repos: `score_change_set`.
- To see whether your new tests actually check your changed Python lines, call `mutation_report`. A surviving mutant means no test fails when that line is wrong: add a test for that case (often a boundary value) unless the change makes no difference. It runs the tests once per mutant and is shown, never scored.
- To see which of your changed Python lines no test executes, call `coverage_map`: it runs the tests once and lists, per test, the lines it ran. A changed line no test executes is untested; add a test that reaches it, or ask whether the line is needed. Shown, never scored.
- Never edit `spec/scoring/*`, `.forge/` or `.github/workflows/` to change a score. `verify_specs` fails any edit to a locked spec, and the gate ignores `.forge/` changes in the PR itself.
