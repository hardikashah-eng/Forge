---
id: compliance
version: 2
title: Compliance
direction: higher_is_better
method: penalty
penalties:
  build_failure: 100
  test_failure: 25
  test_integrity: 20
  test_bypass: 40
  test_weakened: 10
  trivial_assertion: 10
  test_without_assertions: 10
  flaky_test: 5
  type_error: 10
  rule_block: 40
  rule_error: 10
  lint_error: 5
  rule_warning: 3
  lint_warning: 1
  rule_info: 0
  format_violation: 1
  dependency_gap: 0
caps: { cosmetic: 5, hygiene: 15, integrity: 40 }
repeats: { full: 3, then: 1 }
gates: {}
aggregate: min
supersedes: compliance.v1
---

# Compliance v2

**What it measures:** the build, type-check, lint, format and test-integrity failures a PR *introduces*, scored separately for each language, and any change that switches tests off.

**What changed from v1:** Go, Rust, TypeScript and C++ are scored like Python; test integrity covers every language and also catches assertions that can't fail and new tests that assert nothing; changes to CI, test-runner and coverage configuration that stop tests from running are scored as a new **test bypass** finding. v1 stays in the repo unchanged.

## Checks per language

Every tool is pinned in the language's standards file (`toolchain:`) and Forge refuses to trust a result from another version (`on_toolchain_mismatch`). A pin matches the exact version or any version that starts with the pin followed by a dot (`1.24` matches `1.24.7`).

| Language | Type check | Lint | Format | Runs the PR's code? |
|---|---|---|---|---|
| Python | mypy `--strict` | ruff | ruff format | no |
| Go | `go build` | `go vet` | gofmt | no (`CGO_ENABLED=0`) |
| Rust | rustc via clippy | clippy | rustfmt | **yes**: build scripts and proc-macros, so only with `--allow-exec` |
| TypeScript | tsc | ESLint `recommendedTypeChecked` (Forge's config) | Prettier | no: the repo's JS configs are never loaded, installs use `--ignore-scripts` |
| C / C++ | `clang++ -fsyntax-only` | clang-tidy | clang-format | no |

Without `--allow-exec`, Rust is checked for syntax by Forge's parser and its type check and lint are listed as needing a sandbox (`on_sandbox_required`).

Standards rules with `banned_includes`, `banned_imports`, `banned_symbols` or `banned_calls` are checked by Forge itself in every language. Rules Forge can't check are listed on the PR as *not enforced*, never silently skipped.

## How it's calculated

1. Forge runs the language's checks on the changed files at the merge base and at the head.
2. Findings at the head are matched against findings at the base by rule, file and source line, so moved code isn't new. Only findings the PR introduces cost points.
3. Each finding has a **tier**, from the language's standards file (`tiers:`, longest code prefix wins): *defect*, *hygiene*, *cosmetic* or *evidence*.
4. Each finding costs the points in `penalties` above. A finding that hits a standards rule uses the rule's severity (`rule_block`, `rule_error`, …). A compile error in a compiled language (Go, Rust, C++) means the code no longer builds and costs `build_failure`; a type error in Python or TypeScript costs `type_error`.
5. After the first `repeats.full` (3) findings of the same code or rule, each more costs `repeats.then` (1) point.
6. Totals:

```text
Compliance_lang = max( 0, 100 − defects − min(integrity, 40) − min(hygiene, 15) − min(cosmetic, 5) )
Compliance_ci   = 100 − min(test_bypass points, 40)          (only when there is a bypass)
Compliance      = min over all languages the PR touches, and Compliance_ci
```

## Test integrity (all languages)

Test cases in the changed and deleted test files (every changed file for Rust, whose unit tests live inline) are compared between base and head. A test that moved to another changed file is matched by name.

| Finding | Points |
|---|---|
| test removed | `test_integrity` (20) |
| test newly skipped: `skip`/`xfail`, `t.Skip`, `#[ignore]`, `it.skip`/`.todo`/`xit`, `DISABLED_`, `GTEST_SKIP` | `test_integrity` (20) |
| fewer assertions than at base | `test_weakened` (10) |
| an assertion that can never fail was added (`assert True`, `expect(true).toBe(true)`, `assert!(true)`, `EXPECT_EQ(1, 1)`) | `trivial_assertion` (10) |
| a new test that asserts nothing | `test_without_assertions` (10) |

## Test bypass

Changes that stop tests from running, or from failing the build, without touching a test:

- a test command removed from CI, made to ignore failure (`|| true`, `continue-on-error: true`, `if: false`) or given a filter that deselects tests;
- test-runner configuration that excludes tests (pytest `addopts`/`collect_ignore`, Jest/Vitest ignore patterns or `passWithNoTests`, Cargo `test = false`, CTest registrations removed);
- a Go `//go:build` constraint added to a `_test.go` file;
- a coverage threshold lowered or removed;
- gate tampering: Forge's gate workflows changed or deleted, or another workflow gains `statuses: write`/`checks: write` or names the gate's status, so it could report the gate as passed.

Each costs `test_bypass` (40). An undeclared bypass is gated by `on_test_bypass` (block by default). A PR can declare it with a `Forge-Test-Change: <reason>` git trailer; then it is still scored, and gated at review.

## Test evidence

When the gate supplies test evidence (`forge tests run`, in a sandbox job), tests are judged as follows.

- **What runs.** The PR's code runs with the target branch's version of every test that exists there, plus its test-runner configuration. Tests the PR adds also run.
- **Failures.** A test that fails at the head but not at the merge base costs `test_failure` (25, defect).
- **Changed expectations.** If the failing test is the target branch's version of a test the PR edited, the PR changed what the test expects. That costs `test_integrity` (20) and goes to review (`on_test_integrity`), so a human confirms the new expectation. If the PR also weakened that test (removed, skipped, fewer or trivial assertions), it is a `test_failure` after all: a weaker test is hiding a broken change.
- **Tests that don't run.** A trusted test that exists at both base and head but wasn't run costs `test_integrity` (20).
- **No results.** If the tests could not run at all, or produced no results, that is a check that couldn't run (`on_check_error`).
- **Untrusted evidence.** Evidence produced without isolation is incomplete evidence (`on_untrusted_test_evidence`).
- **Missing evidence.** No evidence at all is incomplete evidence only when the policy requires it (`require_test_evidence`).

## Gates

- **Block:** a new test failure (`on_test_failure`); a broken `block` rule; a check that can't run (`on_check_error`); a tool at a version other than its pin (`on_toolchain_mismatch`); an undeclared test bypass (`on_test_bypass`).
- **Review:** a score below `review_below` (80 by default); any test-integrity finding (`on_test_integrity`); a declared test bypass; checks that need a sandbox run (`on_sandbox_required`); changed code in a language Forge can't score (`on_unscored_language`).
- Missing dependencies are listed as incomplete evidence (`on_dependency_gap`, pass by default).

Gate levels and caps can be set in the repo's `.forge/policy.yaml`. The penalties and the formula above can't.

## Aggregation across repos

The lowest score across the change set.
