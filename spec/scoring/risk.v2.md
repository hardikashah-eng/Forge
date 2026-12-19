---
id: risk
version: 2
title: Risk
direction: lower_is_better
likelihood:
  - id: bugfix
    label: Bug-fix commits touching the file in the last 365 days
    good: 0
    bad: 5
    weight: 0.30
  - id: churn
    label: Commits touching the file in the last 90 days
    good: 0
    bad: 20
    weight: 0.20
  - id: fan_in
    label: Other files referring to the unit
    good: 0
    bad: 50
    weight: 0.20
  - id: test_gap
    label: No test refers to the unit
    good: 0
    bad: 1
    weight: 0.20
  - id: change_type
    label: Kind of change (0 body, 0.5 signature, 1 concurrency/build/schema)
    good: 0
    bad: 1
    weight: 0.10
blend: { worst: 0.7, line_weighted: 0.3 }
default_criticality: 0.2
bugfix_pattern: "\\b(fix|fixes|fixed|bug|revert|hotfix|regression)\\b"
build_paths: ["pyproject.toml", "setup.py", "setup.cfg", "**/Dockerfile", ".github/**", "**/*.proto", "**/*.sql", "**/migrations/**"]
concurrency_modules: [threading, asyncio, multiprocessing, concurrent]
gates:
  review_above: 40
  block_above: 85
aggregate: max_plus_critical
concurrency_imports:
  go: [sync, sync/atomic, golang.org/x/sync]
  rust: ["std::sync", "std::thread", tokio, crossbeam, rayon, parking_lot]
  typescript: [worker_threads, cluster]
  cpp: ["<thread>", "<mutex>", "<atomic>", "<future>", "<condition_variable>", "<shared_mutex>"]
supersedes: risk.v1
---

# Risk v2

**What it measures:** how likely the change is to cause a defect, weighted by how critical the code it touches is. Lower is better.

**What changed from v1:** the same formula, now measured for Go, Rust, TypeScript and C++ as well as Python (see *Languages*). Python results are unchanged; v1 stays in the repo, locked.

## Languages (new in v2)

Go, Rust, TypeScript and C++ files are split into **one unit per touched function**, like Python (v1 scored them as one unit per file):

- `fan_in`: files of the same language that use the function's name;
- `test_gap`: 0 when a test of the same language uses the name (Rust inline test modules count), else 1;
- `change_type`: 1 when the file imports a concurrency library from `concurrency_imports`, 0.5 when the function's parameters changed, 1 for build files;
- `bugfix` and `churn` per file, as in v1.

A change outside any function (imports, declarations) is one unit for the file. Python results are identical to v1. Without a reviewed `.forge/risk-profile.yaml`, every unit has the default criticality, so Risk can't rise above `100 × default_criticality`; the scorecard says so.

## Units

A **unit** is a function or method in a non-test Python file whose lines the PR changes (head side, or base side for removed lines). In other code files the unit is the whole file. `lᵤ` is the number of changed lines in the unit.

## Criticality `cᵤ`

From the reviewed risk profile `.forge/risk-profile.yaml` on the **target branch** (never the PR):

```yaml
default: 0.2
rules:                         # most specific matching path wins
  - path: "src/control/brake/**"
    score: 1.0
    reason: "ASIL-D, shipped"
```

Without a profile, every unit gets `default_criticality` (0.2).

## Likelihood `pᵤ`

Each signal is normalized with `norm(x, good, bad) = clamp((x − bad) / (good − bad), 0, 1)`. Then:

```text
pᵤ = Σ wᵢ · (1 − normᵢ)          (weights sum to 1)
```

| Signal | Raw value | Good | Bad | Weight |
|---|---|---|---|---|
| `bugfix` | commits on the target branch touching the unit's file in the 365 days before the base commit whose message matches `bugfix_pattern` | 0 | 5 | 0.30 |
| `churn` | commits touching the file in the 90 days before the base commit | 0 | 20 | 0.20 |
| `fan_in` | other Python files at the head that refer to the unit's name | 0 | 50 | 0.20 |
| `test_gap` | 1 when no test file refers to the unit's name, else 0 | 0 | 1 | 0.20 |
| `change_type` | 1 for build, CI or schema files (`build_paths`) or code using `concurrency_modules`; 0.5 when the function's parameters changed; else 0 | 0 | 1 | 0.10 |

Dates are taken from the **base commit**, never from the clock, so the same PR always gets the same history.

## Score

```text
rᵤ   = cᵤ × pᵤ
Risk = 100 × ( 0.7 × maxᵤ rᵤ  +  0.3 × Σ lᵤ·rᵤ / Σ lᵤ )
```

The worst unit dominates, so one risky line in a critical file isn't diluted by many safe ones. Arithmetic is exact, and the result is rounded once, half up. If the PR changes no code, the score is `n/a`.

## Gate

Review when Risk is above 40. **Block** when it is above 85.

## Aggregation across repos

The highest PR risk, plus 5 for each additional repo whose highest-criticality unit has `c ≥ 0.8`, capped at 100.

## Validation

These weights are the v1 starting point. They are not yet shown to predict defects. Backtesting against reverts and follow-up fixes (roadmap days 61–75) will produce `risk.v2.md` with fitted weights, and v1 stays here for audit.
