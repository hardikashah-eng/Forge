# Scope spread with a declared scope: count areas of files outside it

Status: **built** (bug fix). December 24, 2026. No locked spec changes.

## The problem

With a `Forge-Scope` trailer, Scope's `spread` signal is "areas touched outside it" (`scope.v2`, weight 0.25, good 0, bad 3). An area is the first two directories of a non-test code file (`src/pkg/auth/x.py` → `src/pkg`).

The code decided whether an *area* was outside the scope by probing a made-up file in it: `globs.match(area + "/x", glob)`. That probe only works when a glob is at least as wide as the area. Any narrower scope counted the area as outside, even when every changed file was inside the scope:

| Declared scope | Changed files | Fluff | Spread on `main` |
|---|---|---|---|
| `src/pkg/auth/**, tests/test_auth.py` (the spec's own example) | `src/pkg/auth/login.py`, `tests/test_auth.py` | 0 | **1** |
| `src/pkg/auth/login.py` | `src/pkg/auth/login.py` | 0 | **1** |
| `setup.py` | `setup.py` (area `.`) | 0 | **1** |
| `src/pkg/*` | `src/pkg/auth/login.py` (`*` stops at `/`) | 1.0 | **0** |

The first PR scores Scope 89 instead of 100 for doing exactly what it declared. Fluff and spread also disagreed about the last row: fluff charged the file as outside the scope, spread didn't.

## The fix

`spread` with a declared scope is the number of distinct areas of non-test code files that the scope's globs don't match: the same `globs.match_any(path, declared)` test that already sends a file's lines to fluff. Without a declared scope nothing changes (`areas − 1`).

## What can move

- Scope's `spread` raw value, its score and the Scope gate (review below 60), only for PRs with a `Forge-Scope` trailer.
- Usually down to 0 for PRs that stay inside a scope narrower than two directories, so Scope goes up: 8 to 11 points per wrongly counted area (depending on which other signals are measured), spread's whole share at three. A REVIEW can become PASS.
- Up, for a file the scope's globs miss while its area's probe matched (the `src/pkg/*` row). Such a file was already fluff.
- The scorecard fingerprint of any PR whose spread value changes. No other dimension, signal or gate.

## Trade-offs and assumptions

- "Areas touched outside it" is read as "areas where the PR changed a file the scope doesn't cover". The other reading (an area is outside unless a glob covers the whole area) would charge a PR for declaring a precise scope, including the spec's own example.
- Test files still have no area, so a test file outside the scope adds fluff but not spread, as before.
- Deleted files count like changed ones, as before.
