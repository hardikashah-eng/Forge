# How the 0–100 scores are calculated

> **The authoritative, locked formulas live in [`spec/scoring/`](../spec/scoring/).** Each dimension's code reads its anchors, weights and gates from that file and pins its hash, so the spec and the implementation can't drift apart, and no PR can change a published spec (see [`spec/README.md`](../spec/README.md)). This page is the original design overview.

Each scorecard dimension has its own formula. Risk, Maintainability, Reusability, Complexity, Readability, Structure and Scope follow the recipe below. Breaks is a count (section 3), and Compliance subtracts penalties (section 10). Custom dimensions use either approach ([dimensions.md](dimensions.md)).

The recipe:

1. Measure a few **raw signals** from the canonical diff, the code at the base and head commits, and the pinned history snapshot.
2. Turn each signal into a value between 0 and 1 with an **anchor**: the value that counts as good and the value that counts as bad.
3. Combine the normalized signals with **weights**.
4. Scale to 0–100 and round once, at the very end.

Anchors and weights live in the reviewed `risk-profile.yaml`. A repo gets the defaults below until you review and change them. Changing an anchor or weight changes the profile commit, and that commit is part of every verdict's fingerprint, so a scoring change is never silent.

---

## 1. Shared definitions

### Canonical diff

All line counts use the canonical diff, never the raw one:

- Hunks whose syntax tree is unchanged (whitespace, formatting, reordered imports) are left out of the counted lines. They still count as fluff under **Scope**.
- Paths under `fluff.exclude` (generated, vendored or third-party code) are left out entirely.
- A **unit** is a function or method when the language parser can find one; otherwise it is the file.

`L` is the number of changed lines (added plus modified) in the canonical diff.

### Normalizing a signal

```text
norm(x, good, bad) = clamp( (x − bad) / (good − bad), 0, 1 )
```

`norm` is 1 when `x` reaches the good anchor, 0 when it reaches the bad anchor, and linear in between. It works in either direction. For example, with `good = 0` and `bad = 0.3`, a fluff ratio of 0.09 gives `(0.09 − 0.3) / (0 − 0.3) = 0.7`.

### Combining signals

```text
higher-is-better dimension:  score = 100 × Σ wᵢ·nᵢ / Σ wᵢ
lower-is-better dimension:   score = 100 × Σ wᵢ·(1 − nᵢ) / Σ wᵢ
```

Risk has its own formula (section 2), Breaks is a count (section 3), and Compliance subtracts penalties (section 10). The other six use one of these two lines.

### Determinism rules

- All arithmetic is fixed-point (integers scaled by 10⁶), so every machine and every agent gets the same digits.
- Rounding happens once, at the end, half up to a whole number.
- Linters, parsers and coverage tools run at the versions pinned by the scorer version.
- **Missing signals.** If a signal can't be measured (for example, no coverage report), it is dropped and the remaining weights are rescaled. The dimension is marked `partial`. If more than half of a dimension's weight is missing, the dimension reports `n/a` and its gate falls back to human review.

---

## 2. Risk (0–100, lower is better)

For each changed unit `u`:

- `cᵤ` is the **criticality** from the reviewed profile, between 0 and 1. The most specific matching rule wins.
- `pᵤ` is the **likelihood** of a defect, between 0 and 1, built from five signals:

  | Signal | Good | Bad | Weight |
  |---|---|---|---|
  | Bug-fix commits touching the unit in the last 12 months | 0 | 5 | 0.30 |
  | Churn: commits touching the unit in the last 90 days | 0 | 20 | 0.20 |
  | Fan-in: callers and dependents of the unit | 0 | 50 | 0.20 |
  | Test gap: 1 − coverage of the unit | 0 | 1 | 0.20 |
  | Change type: 0 for a body change, 0.5 for a signature change, 1 for a concurrency, schema or build change | 0 | 1 | 0.10 |

  `pᵤ = Σ wᵢ·(1 − nᵢ)`.

  Once the repo has enough labelled history (reverted or bug-linked PRs), `propose_profile` can fit a logistic model in place of these fixed weights. Its coefficients are frozen into the profile at review time, so they don't drift.

- `rᵤ = cᵤ × pᵤ` is the unit's risk.

The PR's risk blends the single worst unit with the line-weighted average, so one risky line in a critical file can't be diluted by many safe lines:

```text
Risk = 100 × ( 0.7 × maxᵤ rᵤ  +  0.3 × Σ lᵤ·rᵤ / Σ lᵤ )
```

Here `lᵤ` is the number of changed lines in unit `u`.

---

## 3. Breaks (a count, plus a 0–100 severity, lower is better)

Breaks gates on the **count** of break events. Severity is reported alongside to rank them.

| Event | How it's detected | Points |
|---|---|---|
| A public symbol removed or renamed while it still has callers outside the PR | Call or build graph at the base commit | 30 |
| A signature change that existing callers don't match | Call graph plus a type or arity check | 25 |
| A schema, proto, API or config contract changed incompatibly | Schema diff rules for each format | 30 |
| A test deleted or skipped, or its assertions reduced | Test inventory and assertion count, before vs after | 20 |
| Default behavior changed for a feature the profile marks as shipped | Profile `shipped:` paths plus a change to defaults or flags | 15 |

```text
Severity = min( 100, Σ points × (0.5 + cᵤ) )
```

A break listed in the PR description under `Breaks:`, with its migration, still counts. The difference is that its gate goes to review instead of block.

---

## 4. Maintainability (0–100, higher is better)

| Signal | Good | Bad | Weight |
|---|---|---|---|
| Coverage of the changed lines | 0.90 | 0.50 | 0.40 |
| Test lines added ÷ production lines added | 0.50 | 0 | 0.25 |
| Share of new public symbols with a doc comment | 1 | 0 | 0.15 |
| New external dependencies, counting transitive ones | 0 | 3 | 0.20 |

Complexity and readability are left out on purpose, because they have their own dimensions. Counting them here too would score the same problem twice.

---

## 5. Reusability (0–100, higher is better)

| Signal | Good | Bad | Weight |
|---|---|---|---|
| Share of added lines that clone existing code or each other (token clones of 50 tokens or more) | 0 | 0.20 | 0.45 |
| Added functions that re-implement an existing repo function (token or syntax-tree similarity of 0.85 or more) | 0 | 2 | 0.35 |
| Share of new shared or public interfaces that come with docs and tests | 1 | 0 | 0.20 |

The last signal is dropped when the PR adds no new public interface.

---

## 6. Complexity (0–100, lower is better, plus the % change)

Cognitive complexity is measured per function, at the base and head commits.

| Signal | Good | Bad | Weight |
|---|---|---|---|
| Change in total complexity of modified functions: (after − before) ÷ max(before, 1) | 0% | +50% | 0.50 |
| Highest complexity of any touched or new function after the change | 10 | 40 | 0.50 |

The score uses the lower-is-better combination. The % change is also shown on its own, because the default gate keys on it. A refactor that reduces complexity clamps to the best value, so it never scores worse than a change that leaves complexity alone.

---

## 7. Readability (0–100, higher is better)

Measured on the touched functions after the change:

| Signal | Good | Bad | Weight |
|---|---|---|---|
| Function length in lines, averaged across touched functions | 40 | 120 | 0.30 |
| Deepest nesting level, averaged across touched functions | 3 | 6 | 0.25 |
| Readability-category lint findings (naming, length) per 100 changed lines | 0 | 5 | 0.30 |
| Share of complex functions (cognitive complexity of 15 or more) that have a comment explaining them | 1 | 0 | 0.15 |

The last signal is dropped when no touched function reaches complexity 15. Only lint rules tagged `category: readability` count here; all other lint findings count in Compliance, so no finding is scored twice.

---

## 8. Structure (0–100, higher is better)

| Signal | Good | Bad | Weight |
|---|---|---|---|
| New module-level dependency cycles (any cycle gives 0) | 0 | 1 | 0.30 |
| Layer violations against the profile's `layers:` rules | 0 | 2 | 0.25 |
| Imports of another module's internals (`internal/`, `_private`, `impl`) | 0 | 3 | 0.20 |
| New dependency edges between modules | 0 | 5 | 0.15 |
| Largest changed file, in lines after the change | 400 | 1500 | 0.10 |

A new cycle also blocks the PR through its own gate, whatever the total.

---

## 9. Scope (0–100, higher means narrower)

| Signal | Good | Bad | Weight |
|---|---|---|---|
| Fluff ratio: incidental lines ÷ raw changed lines | 0 | 0.30 | 0.35 |
| Modules touched beyond the task's declared scope | 0 | 3 | 0.25 |
| Size ratio: `L` ÷ the 75th-percentile size of past merged PRs of the same change type | 1 | 3 | 0.25 |
| Share of added functions with no caller and no test | 0 | 0.30 | 0.15 |

**Incidental lines** are formatting-only hunks, renames and moves the task didn't need, and edits in files outside the declared scope.

**Declared scope** comes from the PR's `Scope:` line or the linked ticket. Without either, it is inferred as the modules holding most of the changed lines.

### Worked example

| Signal | Raw value | Normalized | Weighted |
|---|---|---|---|
| Fluff ratio | 0.09 | (0.09 − 0.30) ÷ (0 − 0.30) = 0.700 | 0.35 × 0.700 = 0.2450 |
| Extra modules | 1 | (1 − 3) ÷ (0 − 3) = 0.667 | 0.25 × 0.667 = 0.1667 |
| Size ratio | 1.9 | (1.9 − 3) ÷ (1 − 3) = 0.550 | 0.25 × 0.550 = 0.1375 |
| Dead additions | 0.03 | (0.03 − 0.30) ÷ (0 − 0.30) = 0.900 | 0.15 × 0.900 = 0.1350 |

Scope = 100 × 0.6842 = **68**.

---

## 10. Compliance (0–100, higher is better)

Start at 100 and subtract points for each check failure the PR introduces (failures already present at the base commit cost nothing):

```text
Compliance_lang = max( 0, 100 − Σ penalties of new findings in that language )
Compliance      = min over all languages the PR touches
```

Build failures and new test failures always block. The penalty table, the per-language standards files and how to change them are in [compliance.md](compliance.md).

---

## 11. Multi-repo change sets

Each dimension is aggregated on its own. Nothing is averaged across dimensions.

| Dimension | Change-set value |
|---|---|
| Risk | Highest PR risk, plus 5 for each additional repo with criticality of 0.8 or more touched; capped at 100 |
| Breaks | Sum of counts; severity recomputed over all events |
| Structure | Lowest PR score; cycles are checked across repo boundaries too |
| Compliance | Lowest PR score |
| Custom dimensions | As set by the dimension's `aggregate` field |
| Scope | Recomputed on the union: lines added up, modules de-duplicated |
| Maintainability, Reusability, Complexity, Readability | Average of the PR scores, weighted by changed lines |

The set's verdict says whether it may merge; [`forge linked-merge`](linked-merge.md) holds every member's merge until all of them are approved, green and mergeable at the scored commits, so they merge together or not at all.

---

## 12. Calibrating the anchors

The defaults above are starting points. During profile review, `propose_profile` suggests repo-specific anchors from the history snapshot: the good anchor at the 10th percentile and the bad anchor at the 90th percentile of past merged PRs. You accept or edit them, and they are frozen into the profile:

```yaml
scoring:
  scope:
    fluff_ratio:   { good: 0.0, bad: 0.30, weight: 0.35 }
    extra_modules: { good: 0,   bad: 3,    weight: 0.25 }
    size_ratio:    { good: 1.0, bad: 3.0,  weight: 0.25 }
    dead_additions:{ good: 0.0, bad: 0.30, weight: 0.15 }
  # ...one block per dimension; anything left out uses the scorer's defaults
```

Recalibration works the same way: `detect_drift` proposes new anchors, and they apply only after you review them.
