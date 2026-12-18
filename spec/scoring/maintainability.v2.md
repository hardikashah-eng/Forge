---
id: maintainability
version: 2
title: Maintainability
direction: higher_is_better
signals:
  - id: coverage
    label: Coverage of changed lines
    good: 0.90
    bad: 0.50
    weight: 0.40
  - id: tests
    label: Test lines added ÷ production lines added
    good: 0.50
    bad: 0.0
    weight: 0.25
  - id: docs
    label: Share of new public symbols with a docstring
    good: 1
    bad: 0
    weight: 0.15
  - id: dependencies
    label: New external dependencies
    good: 0
    bad: 3
    weight: 0.20
coverage_env: FORGE_COVERAGE
gates:
  review_below: 60
aggregate: weighted_mean
supersedes: maintainability.v1
---

# Maintainability v2

**What it measures:** whether the PR leaves the code easy to keep working on: tested, documented, and without new dependencies it doesn't need. Higher is better.

**What changed from v1:** the same formula, now measured for Go, Rust, TypeScript and C++ as well as Python (see *Languages*). Python results are unchanged; v1 stays in the repo, locked.

## Languages (new in v2)

- **Tests** counts added test lines and production lines in every language (Rust unit tests inline in source files count as production lines; files under `tests/` are test lines).
- **Docs** adds new public functions and methods in Go, Rust, TypeScript and C++ with a doc comment in the language's style (`//` above a Go declaration, `///` or `/** */` in Rust, `/** */` in TypeScript, `//` or `/** */` above a C++ declaration).
- **Dependencies** also reads `go.mod` (direct requires), `Cargo.toml` (all dependency tables), `package.json` (dependencies, dev, peer and optional), `vcpkg.json` and `conanfile.txt`, anywhere in the tree except vendored folders. Each is named by ecosystem (`go:`, `cargo:`, `npm:`, `vcpkg:`, `conan:`).
- **Coverage** reads the same Cobertura report for every language (Go via gocover-cobertura, Rust via cargo-llvm-cov or tarpaulin, TypeScript via Jest/Vitest/c8, C++ via gcovr).

Python results are identical to v1.

Complexity and readability have their own dimensions and aren't counted here, so nothing is scored twice.

## Signals

| Signal | Raw value | Good | Bad | Weight |
|---|---|---|---|---|
| `coverage` | of the added Python lines that the coverage report lists as executable, the share executed at least once | 0.90 | 0.50 | 0.40 |
| `tests` | lines added in test files ÷ lines added in non-test Python files | 0.50 | 0 | 0.25 |
| `docs` | of the new public module-level functions, classes and public methods in non-test files, the share with a docstring | 1 | 0 | 0.15 |
| `dependencies` | dependency names declared at the head but not at the base, in `pyproject.toml` (`[project] dependencies`, `optional-dependencies`, `[dependency-groups]`) and `requirements*.txt` | 0 | 3 | 0.20 |

**Coverage evidence** is a Cobertura XML report (for example `coverage xml`) produced by the trusted CI job that ran the PR's tests. Its path is passed in the `FORGE_COVERAGE` environment variable, and the report's SHA-256 is recorded with the score. Without a report, `coverage` isn't measured. Forge never accepts coverage numbers from the PR or the agent.

`tests` isn't measured when no non-test Python lines are added, and `docs` isn't measured when no public symbol is added. Dependency names are normalized (lower case, with `-`, `_` and `.` equivalent).

## Score

Higher is better:

```text
norm(x, good, bad) = clamp((x − bad) / (good − bad), 0, 1)
Maintainability = 100 × Σ wᵢ·normᵢ / Σ wᵢ     over measured signals
```

Arithmetic is exact, and the result is rounded once, half up. If more than half of the weight can't be measured, the score is `n/a`.

## Gate

Review when Maintainability is below 60.

## Aggregation across repos

Average of the PR scores, weighted by changed lines.
