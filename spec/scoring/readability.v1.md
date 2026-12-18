---
id: readability
version: 1
title: Readability
direction: higher_is_better
signals:
  - id: length
    label: Average length of touched functions (lines)
    good: 40
    bad: 120
    weight: 0.30
  - id: nesting
    label: Average deepest nesting in touched functions
    good: 3
    bad: 6
    weight: 0.25
  - id: naming
    label: Naming findings per 100 changed lines
    good: 0
    bad: 5
    weight: 0.30
  - id: explained
    label: Share of complex touched functions that explain themselves
    good: 1
    bad: 0
    weight: 0.15
complex_threshold: 15
naming_rules: [N]
gates:
  review_below: 60
aggregate: weighted_mean
---

# Readability v1

**What it measures:** whether the code the PR touches is easy to read. Higher is better.

## Scope

Python functions and methods (test files included) whose lines the PR adds or changes, and the changed lines of Python files.

## Signals

| Signal | Raw value | Good | Bad | Weight |
|---|---|---|---|---|
| `length` | average length in lines of touched functions, after the change | 40 | 120 | 0.30 |
| `nesting` | average of each touched function's deepest nesting (`if`, loops, `try`, `with`, `match`) | 3 | 6 | 0.25 |
| `naming` | pep8-naming findings (ruff `N` rules, pinned ruff, isolated config) on changed lines, per 100 changed Python lines | 0 | 5 | 0.30 |
| `explained` | of touched functions with cognitive complexity ≥ 15, the share that have a docstring or at least one comment inside | 1 | 0 | 0.15 |

`length` and `nesting` aren't measured when no function is touched. `explained` isn't measured when no touched function reaches complexity 15. `naming` isn't measured when no Python lines changed.

Naming findings count here and only here: the Compliance dimension never selects the `N` rules, so nothing is scored twice.

## Score

Higher is better:

```text
norm(x, good, bad) = clamp((x − bad) / (good − bad), 0, 1)
Readability = 100 × Σ wᵢ·normᵢ / Σ wᵢ     over measured signals
```

Arithmetic is exact, and the result is rounded once, half up. If more than half of the weight can't be measured, the score is `n/a`.

## Gate

Review when Readability is below 60.

## Aggregation across repos

Average of the PR scores, weighted by changed lines.
