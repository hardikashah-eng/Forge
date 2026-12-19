---
id: scope
version: 2
title: Scope
direction: higher_is_better
signals:
  - id: fluff
    label: Fluff ratio (incidental lines ÷ changed code lines)
    good: 0.0
    bad: 0.30
    weight: 0.35
  - id: spread
    label: Areas touched beyond the task
    good: 0
    bad: 3
    weight: 0.25
  - id: size
    label: Size compared with recent merged changes (× the 75th percentile)
    good: 1.0
    bad: 3.0
    weight: 0.25
  - id: dead
    label: Share of new functions nothing uses
    good: 0.0
    bad: 0.30
    weight: 0.15
history_commits: 50
history_minimum: 10
size_percentile: 75
scope_trailer: Forge-Scope
code_suffixes: [".py", ".c", ".cc", ".cpp", ".h", ".hpp", ".go", ".rs", ".ts", ".tsx", ".js", ".java"]
gates:
  review_below: 60
aggregate: union
supersedes: scope.v1
---

# Scope v2

**What it measures:** whether the PR changes only what its task needs. Higher means narrower, which is better.

**What changed from v1:** the same formula, now measured for Go, Rust, TypeScript and C++ as well as Python (see *Languages*). Python results are unchanged; v1 stays in the repo, locked.

## Languages (new in v2)

For Go, Rust, TypeScript and C++, **formatting-only** changes are found by comparing the code's tokens (the same tokens clone detection uses, comments and whitespace excluded): a file or function whose tokens are unchanged changed no behavior, so its lines count as fluff. **Dead additions** cover new functions in those languages too, counting uses across all files of the same language (and calls elsewhere in the function's own file). Entry points and functions frameworks call by convention are not counted (`main`, `init`, `new`, `default`, `drop`, `fmt`, `constructor`, `render`, and Go `Test`/`Benchmark`/`Example`/`Fuzz` functions). Python results are identical to v1.

## Definitions

- **Changed code lines**: lines added or removed in code files (`code_suffixes`), tests included.
- **Declared scope**: comma-separated path globs in a `Forge-Scope` git trailer of any of the PR's commits, for example `Forge-Scope: src/pkg/auth/**, tests/test_auth.py` as the last paragraph of the message. Only real trailers count, as `git interpret-trailers` parses them, so a sentence that happens to start with the word doesn't declare a scope. It's optional.
- **Area**: the first two directories of a non-test code file's path (`src/pkg/auth/x.py` → `src/pkg`).
- **Incidental lines**: changed lines that don't change behavior or fall outside the task:
  1. lines in a Python function, or a whole Python module, whose syntax tree is identical at base and head (pure formatting, comments or whitespace);
  2. when a scope is declared, every changed line in files outside it.

## Signals

| Signal | Raw value | Good | Bad | Weight |
|---|---|---|---|---|
| `fluff` | incidental lines ÷ changed code lines | 0 | 0.30 | 0.35 |
| `spread` | with a declared scope: areas touched outside it. Without one: distinct areas touched − 1 | 0 | 3 | 0.25 |
| `size` | changed code lines ÷ the 75th percentile of changed code lines in the last 50 first-parent commits on the target branch before the PR | 1 | 3 | 0.25 |
| `dead` | new non-test functions (not decorated, not dunder) whose name is referenced nowhere else in the head tree, ÷ new non-test functions | 0 | 0.30 | 0.15 |

`size` isn't measured when the target branch has fewer than 10 earlier commits. `dead` isn't measured when the PR adds no function. History is read from the repository, so the result depends only on the commits, never on the clock.

## Score

Higher is better:

```text
norm(x, good, bad) = clamp((x − bad) / (good − bad), 0, 1)
Scope = 100 × Σ wᵢ·normᵢ / Σ wᵢ     over measured signals
```

Arithmetic is exact, and the result is rounded once, half up. If the PR changes no code, the score is `n/a`.

## Gate

Review when Scope is below 60.

## Aggregation across repos

Recalculated on the union of the change set: changed lines and incidental lines are added up, and areas are deduplicated.
