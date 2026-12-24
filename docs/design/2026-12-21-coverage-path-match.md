# Changed-line coverage reads each file's own report entry

Status: **fixed** (bug fix in Maintainability's code, no spec change). December 21, 2026.

## Problem

Maintainability's coverage signal reads a Cobertura report (`FORGE_COVERAGE`) and, for each changed production file, looks up that file's line hits. The lookup took the **first** report entry that matched the changed path in any of three ways: equal, the entry ending in `/<path>` (absolute names), or the path ending in `/<entry>` (names relative to a source root).

A report rooted at the package, as `pytest --cov=pkg` writes it, names `src/pkg/geo.py` as `geo.py` and `src/pkg/sub/geo.py` as `sub/geo.py`. Both are suffixes of `src/pkg/sub/geo.py`, and coverage.py lists the root package (`.`) first, so a change to `src/pkg/sub/geo.py` was scored with the hits of `src/pkg/geo.py`. The same happens for every nested `__init__.py`, `utils.py`, `models.py` and so on.

Reproduction on `main` (6e08ca5): a PR changes only `src/pkg/sub/geo.py`; the report says every line of `sub/geo.py` ran and no line of the top-level `geo.py` did. Maintainability reported coverage 0.0 ("0 of 3 changed executable lines"), three "changed line never executed by the tests" items, score 20 and REVIEW. The right answer is coverage 1.0 and no coverage items.

## Fix

`_hits_for(lines, path)` in `src/forge/dimensions/maintainability.py` keeps the same three ways of matching, but picks the entry that shares the most trailing path parts with the changed file. Ties go to an exact match, then to the first entry in report order. This is how `sarif.match_path` already resolves the same question (longest match).

## What can change

- **Maintainability**: the `coverage` signal, its "changed line never executed" items, and so the score and gate, and the scorecard's fingerprint. Only when a coverage report is supplied and a changed file's path has a shorter namesake earlier in the report. Results that were already right don't move.
- No spec file, other dimension, policy field or CLI output format changes.

## Trade-offs and assumptions

- A changed file with no entry of its own can still borrow a namesake's entry (for example a root `utils.py` that the report doesn't list, while `src/utils.py` is listed). Telling those apart needs to know which source root each report entry belongs to, which Cobertura doesn't say per class. Left as it was; the fix only stops a less specific entry from beating a more specific one.
- Ranking counts path parts, not characters, so `sub/geo.py` beats `geo.py` regardless of name lengths.

## Tests

`tests/test_maintainability_coverage_paths.py`: a nested `geo.py` and a nested `__init__.py` read their own entries (both fail on `main`), a top-level file still reads its own, and the helper's ordering, exact-match and no-match cases.
