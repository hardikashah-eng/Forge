# Changed-line coverage places names from several source roots

Status: **fixed** (bug fix in Maintainability's code, no spec change). December 24, 2026.

## Problem

Maintainability's `coverage` signal reads the Cobertura report in `FORGE_COVERAGE`. A `<class>` element gives a file name relative to one of the report's `<source>` roots, but not which one. `_coverage` filed every class under its bare name and under every source, so with several sources the entries for one name all held the same hits, whichever file they came from.

`pytest --cov=pkg_a --cov=pkg_b` (coverage.py with two source directories) names `pkg_a/utils.py` and `pkg_b/utils.py` both `utils.py`. coverage.py keeps one `<class>` per name, so the report holds only one of them; a merged report holds both, and the hits of the later one win line by line. Either way, a change to `pkg_a/utils.py` was scored with hits that may be `pkg_b/utils.py`'s. The same goes for every `__init__.py`, `models.py` and so on that the packages share.

Reproduction on `main` (25101e9): the PR adds a documented function to `pkg_a/utils.py` and no tests; the report has two sources and one `utils.py` class, fully run (it is `pkg_b`'s). Maintainability reported coverage 1.0, score 75, gate pass. The coverage of `pkg_a/utils.py` isn't in the report at all; without it the score is 58 and the gate is review. With a merged report where `pkg_b`'s unrun `utils.py` comes last, `main` reported coverage 0.0, four "changed line never executed" items and score 35, though the changed lines ran.

A related case: a changed file under no source (`tools/utils.py`) matched the bare `utils.py` entry and borrowed `pkg_a/utils.py`'s hits.

## Fix

`_coverage(report, tree)` now takes the head tree; `_changed_line_coverage` passes `ctx.head_tree`. When the report has two or more sources:

1. `_source_dirs` finds the CI checkout's root: the one ancestor shared by every source under which the source's remaining path is a directory of the head tree. Each source becomes a directory of the tree. Paths are only looked up inside the tree (no absolute paths, no `..`).
2. `_keys` looks for each class name under each source directory in the head tree:
   - found under exactly one: the entry is keyed by that file's repository path alone, so it matches that file exactly;
   - found under more than one: the entry is dropped, so neither file is scored with hits that may be the other's;
   - found under none: the usual keys stay, as before.

With one source, no sources, or sources that can't be placed (no single shared root), the keys are exactly what they were. The lookup in `_changed_line_coverage` is unchanged.

The locked spec (`spec/scoring/maintainability.v2.md`) says what the signal measures (the share of the changed executable lines that ran, from the trusted CI report) and doesn't say how report names are matched to repository paths. This fix makes the signal measure that file's lines, or not measure it.

## What can change

- **Maintainability** only, and only with a coverage report that lists two or more `<source>` roots: the `coverage` signal (it can become "not measured" for a name the report can't tell apart), its "changed line never executed" items, and so the score, gate and the scorecard's fingerprint.
- Reports with one or no source: no change. No spec file, other dimension, policy field or CLI output format changes.

## Trade-offs and assumptions

- An ambiguous name is dropped rather than guessed, so a PR touching only such files gets coverage "not measured" and the score is taken over the other signals. That can move a score down (as in the reproduction) or up; it no longer uses another file's numbers.
- No note says why a file wasn't measured. Adding one needs the lookup in `_changed_line_coverage`, which open PR #77 changes; left as a follow-up.
- The checkout root is inferred from the tree. If the sources don't share exactly one root that fits the tree (sources outside the checkout, odd layouts), Forge falls back to the old keys.
- A name is placed by where it exists in the head tree. A file the report lists but the head tree doesn't (generated, deleted) keeps the old keys.

## Tests

`tests/test_maintainability_coverage_sources.py`: eight cases. Six fail on `main`: the two-source survivor case (score 75/pass on `main`), the merged report (coverage 0.0 and four spurious items on `main`), the file under no source, sources that exist on disk as in CI, and the two direct `_coverage` cases. Two pass on `main` and guard what must not change: a name under only one source still reads its entry, and a one-source report reads as before.
