---
id: compliance
version: 1
title: Compliance
direction: higher_is_better
method: penalty
penalties:
  build_failure: 100
  test_failure: 25
  test_integrity: 20
  test_weakened: 10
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
---

# Compliance v1

**What it measures:** the build, type-check, lint, format and test-integrity failures a PR *introduces*, scored separately for each language.

## How it's calculated

1. Forge runs the language's pinned checks (Python: ruff, ruff format, mypy `--strict`) on the changed files at the merge base and at the head.
2. Findings at the head are matched against findings at the base by rule, file and source line, so moved code isn't new. Only findings the PR introduces cost points.
3. Each finding has a **tier**, from the language's standards file (`tiers:`, longest code prefix wins): *defect*, *hygiene*, *cosmetic* or *evidence*.
4. Each finding costs the points in `penalties` above. A finding that hits a standards rule uses the rule's severity (`rule_block`, `rule_error`, …).
5. After the first `repeats.full` (3) findings of the same code or rule, each more costs `repeats.then` (1) point.
6. Totals per language:

```text
Compliance_lang = max( 0, 100 − defects − min(integrity, 40) − min(hygiene, 15) − min(cosmetic, 5) )
Compliance      = min over all languages the PR touches
```

## Test integrity (Python)

Every test function in changed or deleted test files is compared between base and head:

- removed (and not moved to another changed file): `test_integrity` (20)
- newly skipped (`skip`, `xfail` decorators or calls): `test_integrity` (20)
- fewer assertions (`assert`, `self.assert*`, `pytest.raises`): `test_weakened` (10)

## Gates

- **Block:** a broken `block` rule; a check that can't run (`on_check_error`); a tool at a version other than its pin (`on_toolchain_mismatch`).
- **Review:** a score below `review_below` (80 by default); any test-integrity finding (`on_test_integrity`); changed code in a language Forge can't score (`on_unscored_language`).
- Missing dependencies are listed as incomplete evidence (`on_dependency_gap`, pass by default).

Gate levels and caps can be set in the repo's `.forge/policy.yaml`. The penalties and the formula above can't.

## Aggregation across repos

The lowest score across the change set.
