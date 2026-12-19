---
id: reusability
version: 2
title: Reusability
direction: higher_is_better
signals:
  - id: clones
    label: Share of added lines that duplicate existing code
    good: 0.0
    bad: 0.20
    weight: 0.45
  - id: reimplemented
    label: New functions that re-implement an existing one
    good: 0
    bad: 2
    weight: 0.35
  - id: shared_api
    label: Share of new public API that is documented and tested
    good: 1
    bad: 0
    weight: 0.20
clone_window_tokens: 50
similar_min_tokens: 30
similarity: 0.85
gates:
  review_below: 50
aggregate: weighted_mean
supersedes: reusability.v1
---

# Reusability v2

**What it measures:** whether the PR reuses what the codebase already has, instead of copying or re-implementing it, and whether new shared code is usable by others. Higher is better.

**What changed from v1:** the same formula, now measured for Go, Rust, TypeScript and C++ as well as Python (see *Languages*). Python results are unchanged; v1 stays in the repo, locked.

## Languages (new in v2)

Go, Rust, TypeScript and C++ get all three signals, each compared only with code in the same language:

- **clones**: windows of the same tokens (comments and whitespace excluded) as code elsewhere in the tree;
- **reimplemented**: new functions whose name-normalized tokens are at least `similarity` alike to an existing function;
- **shared API**: new public functions and methods (exported in Go, `pub` in Rust, `export` in TypeScript, declared in headers in C++) that have a doc comment and are used by a test of the same language (for Rust, inline test modules count).

Counts are added to Python's before the ratio is taken. Python results are identical to v1.

## Scope

Non-test Python files.

## Signals

| Signal | Raw value | Good | Bad | Weight |
|---|---|---|---|---|
| `clones` | added lines covered by a window of 50 tokens that also appears elsewhere in the head tree, ÷ added lines | 0 | 0.20 | 0.45 |
| `reimplemented` | new functions of 30+ tokens whose token sequence is at least 85% similar to a function that already exists at the base | 0 | 2 | 0.35 |
| `shared_api` | of new public module-level functions and classes, the share that have a docstring and are referenced from a test file | 1 | 0 | 0.20 |

**Tokens.** Python tokens with comments, whitespace and line structure removed. Numbers and strings are normalized for `clones`, so copies with different literals still match. For `reimplemented`, names are normalized too, so a copy with renamed variables still matches. Similarity is `difflib.SequenceMatcher.ratio()` on the token sequences. Only base functions within ±30% of the new function's length are compared.

`clones` isn't measured when no non-test Python lines are added. `reimplemented` is always measured (0 when the PR adds no function). `shared_api` isn't measured when no public symbol is added.

## Score

Higher is better:

```text
norm(x, good, bad) = clamp((x − bad) / (good − bad), 0, 1)
Reusability = 100 × Σ wᵢ·normᵢ / Σ wᵢ     over measured signals
```

Arithmetic is exact, and the result is rounded once, half up.

## Gate

Review when Reusability is below 50.

## Aggregation across repos

Average of the PR scores, weighted by changed lines.
