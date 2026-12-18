---
id: reusability
version: 1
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
---

# Reusability v1

**What it measures:** whether the PR reuses what the codebase already has, instead of copying or re-implementing it, and whether new shared code is usable by others. Higher is better.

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
