---
id: structure
version: 2
title: Structure
direction: higher_is_better
signals:
  - id: cycles
    label: New import cycles between modules
    good: 0
    bad: 1
    weight: 0.30
  - id: layers
    label: New layer violations
    good: 0
    bad: 2
    weight: 0.25
  - id: internals
    label: New imports of another component's internals
    good: 0
    bad: 3
    weight: 0.20
  - id: coupling
    label: New dependency edges between components
    good: 0
    bad: 5
    weight: 0.15
  - id: file_size
    label: Largest changed file (lines)
    good: 400
    bad: 1500
    weight: 0.10
component_depth: 2
internal_markers: [internal, impl, _impl]
gates:
  review_below: 60
block_on_new_cycle: true
aggregate: min
supersedes: structure.v1
---

# Structure v2

**What it measures:** whether the PR keeps the code modular. Higher is better.

**What changed from v1:** the same formula, now measured for Go, Rust, TypeScript and C++ as well as Python (see *Languages*). Python results are unchanged; v1 stays in the repo, locked.

## Languages (new in v2)

Go, Rust, TypeScript and C++ each get their own import graph, built from the code model at base and head; only edges and cycles new at the head count, as for Python:

| Language | A node is | An edge is |
|---|---|---|
| Go | a package (its directory) | an import whose path starts with a module path from a `go.mod` in the tree |
| Rust | a module (`src/a/b.rs` or `src/a/b/mod.rs` → `src/a/b`; `lib.rs`/`main.rs` → the crate's `src`) | a `use crate::…`, `super::…` or `self::…` path, resolved to the longest module that exists |
| TypeScript | a file without its extension (`index` folds into its folder) | a relative import (`./`, `../`) that resolves to a file in the tree |
| C++ | a file | a quoted `#include` that resolves relative to the file, the repo root, `include/` or `src/` |

Nodes are paths, so a component is the first `component_depth` path segments, internals are path segments in `internal_markers` or starting with `_`, and layers in `.forge/layers.yaml` may list path prefixes. Python results are identical to v1.

## The module graph

Every non-test Python file in the tree is a module (`src/pkg/a/b.py` → `pkg.a.b`, `pkg/__init__.py` → `pkg`). An import becomes an edge to the longest module name it refers to, and imports of anything outside the repo are ignored. A module's **component** is the first `component_depth` (2) parts of its name, for example `pkg.storage`. The graph is built at the base and at the head. Only edges **new at the head** are charged, so existing debt costs nothing.

## Signals

| Signal | Raw value | Good | Bad | Weight |
|---|---|---|---|---|
| `cycles` | import cycles (strongly connected components of two or more modules) at the head that aren't contained in a cycle that already existed at the base | 0 | 1 | 0.30 |
| `layers` | new edges that break the repo's layer rules: in `.forge/layers.yaml`, a module may import only from its own layer or lower ones | 0 | 2 | 0.25 |
| `internals` | new edges from a changed file into another component's internals: a module whose name has a part starting with `_` (not `__init__`) or one of `internal`, `impl`, `_impl` | 0 | 3 | 0.20 |
| `coupling` | new edges, from changed files, between different components | 0 | 5 | 0.15 |
| `file_size` | the largest changed Python file at the head, in lines | 400 | 1500 | 0.10 |

When the repo declares no layers, `layers` is 0 (nothing to violate).

`.forge/layers.yaml` (read from the target branch, like all policy) lists layers from top to bottom:

```yaml
layers:
  - [pkg.api, pkg.cli]       # top: may import everything below
  - [pkg.service]
  - [pkg.storage, pkg.util]  # bottom: may not import upward
```

## Score

Higher is better:

```text
norm(x, good, bad) = clamp((x − bad) / (good − bad), 0, 1)
Structure = 100 × Σ wᵢ·normᵢ / Σ wᵢ
```

Arithmetic is exact, and the result is rounded once, half up. If the PR changes no Python file, the score is `n/a`.

## Gate

**Block** when the PR creates a new import cycle (`block_on_new_cycle`). Review when Structure is below 60.

## Aggregation across repos

The lowest PR score. Cycles are also checked across repos once the change set is linked.
