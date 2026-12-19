---
id: breaks
version: 2
title: Breaks
direction: lower_is_better
method: penalty
points:
  removed_used: 30
  removed_unused: 10
  signature_used: 25
  signature_unused: 10
default_criticality: 0.5
declare_trailer: Forge-Breaks
aggregate: sum
supersedes: breaks.v1
---

# Breaks v2

**What it measures:** existing code the PR breaks, meaning public functions, classes and methods that are removed, or that change in a way their callers don't match. Lower is better. This dimension gates on the **count** of breaks; the 0–100 severity ranks them.

**What changed from v1:** the same formula, now measured for Go, Rust, TypeScript and C++ as well as Python (see *Languages*). Python results are unchanged; v1 stays in the repo, locked.

## Languages (new in v2)

Go, Rust, TypeScript and C++ public API comes from the code model: exported Go functions and methods, `pub` Rust items, `export`ed TypeScript functions, classes and methods, and C++ functions declared in headers. A public function that is removed, loses a parameter or gains a required one is a break; it is *used* when its name appears in another file of the same language. Points, criticality and gates are as in v1. Python results are identical to v1.

## Events (Python)

For every changed or deleted non-test Python file, the public API at the base (module-level functions and classes not starting with `_`, and their public methods) is compared with the head.

| Event | When | Points |
|---|---|---|
| `removed_used` | a public symbol is gone at the head, and a file the PR doesn't change still refers to its name | 30 |
| `removed_unused` | a public symbol is gone, with no remaining reference in this repo (it may still break users of the package) | 10 |
| `signature_used` | a function or method still exists, but a base parameter was removed, or a new required parameter was added, and a file the PR doesn't change refers to its name | 25 |
| `signature_unused` | the same signature change, with no remaining reference in this repo | 10 |

"Refers to its name" means the name appears as a name, attribute or import in another file, tests included. Callers are found by name across the head tree: no code runs. Removed and skipped tests are counted by the Compliance dimension (test integrity), not here, so nothing is scored twice.

## Severity

```text
Breaks = min( 100, Σ points × (0.5 + c) )
```

`c` is the criticality of the file from the reviewed risk profile (`.forge/risk-profile.yaml` on the target branch; the most specific matching rule wins), or 0.5 when there's no profile. Arithmetic is exact, and the result is rounded once, half up. With no breaks, the score is 0.

## Gate

- **Block** when any `removed_used` or `signature_used` event exists, unless the PR declares its breaks with a `Forge-Breaks: <what and the migration>` git trailer (the last paragraph of a commit message; only real trailers count). A declared break goes to **review** instead.
- **Review** for `removed_unused` and `signature_unused` events.

## Aggregation across repos

Event counts are added up, and severity is recalculated over all events.
