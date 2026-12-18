---
id: complexity
version: 1
title: Complexity
direction: lower_is_better
signals:
  - id: growth
    label: Complexity growth in modified functions
    good: 0.0
    bad: 0.5
    weight: 0.5
  - id: peak
    label: Most complex touched function
    good: 10
    bad: 40
    weight: 0.5
gates:
  review_above: 50
aggregate: weighted_mean
---

# Complexity v1

**What it measures:** how much harder the code the PR touches has become to follow. Lower is better.

## Scope

Python functions and methods in non-test files whose lines the PR adds or changes ("touched" functions). A function is **modified** if a function with the same qualified name exists at the same path at the base; otherwise it is **new**. Test files are excluded: test complexity is judged by Readability.

## Measuring complexity

Cognitive complexity, following SonarSource's definition as applied to Python:

- +1, plus the current nesting level, for each `if`, `for`, `while`, `except`, `match` and conditional expression;
- +1 for each `elif` and `else` branch;
- +1 for each sequence of boolean operators (`and`, `or`);
- +1 for a recursive call;
- nested functions and lambdas raise the nesting level.

## Signals

| Signal | Raw value | Good | Bad | Weight |
|---|---|---|---|---|
| `growth` | (Σ after − Σ before) ÷ max(Σ before, 1), over modified functions | 0 (no growth) | 0.5 (+50%) | 0.5 |
| `peak` | highest complexity of any touched function (modified or new) after the change | 10 | 40 | 0.5 |

`growth` isn't measured when the PR modifies no existing function (only new ones), and `peak` isn't measured when no function is touched. A refactor that reduces complexity clamps to the good anchor, so it never scores worse than leaving the code alone.

## Score

Lower is better:

```text
norm(x, good, bad) = clamp((x − bad) / (good − bad), 0, 1)
Complexity = 100 × Σ wᵢ·(1 − normᵢ) / Σ wᵢ     over measured signals
```

Arithmetic is exact, and the result is rounded once, half up. If no function is touched, the score is `n/a`.

## Gate

Review when Complexity is above 50.

## Aggregation across repos

Average of the PR scores, weighted by changed lines.
