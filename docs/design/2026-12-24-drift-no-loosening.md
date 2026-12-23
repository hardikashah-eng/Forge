# detect-drift never lowers a file through a rule it adds

Status: **built** (bug fix). December 24, 2026.

No locked spec changes. Scores and gate rules are unchanged; what changes is the proposal
`forge detect-drift` (MCP `detect_drift`) writes to `.forge/risk-profile.drift.yaml`.

## Problem

`docs/drift.md` promises that drift never proposes lowering a score. The proposal broke that
promise for files under a newly added rule.

`custom_dimensions.criticality` gives a file the score of the **longest** matching pattern.
When drift finds a hot spot for an area the reviewed profile has no rule for (say
`src/app/**`), `_apply` appends a rule for that pattern. That new rule is longer than any
shorter reviewed glob that also matches files in the area (`**/ui*`, `**/*.sql`,
`**/auth*`), so it outranks it for every file both match. A file the reviewer rated 0.9 drops
to the area's proposed score.

Reproduced on `main` (25101e9a) with a reviewed profile of `**/ui*: 0.9`,
`**/*.sql: 0.8`, default 0.1, and a bug-fix-heavy `src/app/`:

| File | Reviewed | Proposal on main | Proposal after the fix |
|---|---|---|---|
| `src/app/ui.py` | 0.9 | **0.4** | 0.9 |
| `src/app/schema.sql` | 0.8 | **0.4** | 0.8 |
| `src/app/labels.py` | 0.1 | 0.4 | 0.4 |

A reviewer who adopts the proposal as written lowers Risk's criticality for those files, and
the drift table never mentions it: the only finding shown is a raise.

## Fix

After `_apply` makes its raises, `_keep_reviewed` checks every file a newly added rule
matches. Where the proposal's criticality is below the reviewed one, it adds an exact-path
rule at the reviewed score (`status: proposed`, `was:`, and `drift: kept at the reviewed
score: <rule> would lower it`), inserted just ahead of the new rule.

- An exact path is longer than the area rule that covers it whenever the part after the
  directory is three or more characters; at equal length the first rule wins, which is why
  the pin goes ahead of the rule it guards.
- Only added rules are checked. A reviewed rule drift raises keeps `max(proposed, reviewed)`,
  so it can't lower anything.
- The files checked are every file in the tree at the revision (`git ls-tree -r -z`), not
  only the code files the scan scores: Risk applies the profile to schema, CI and build files
  too.

## Trade-offs and assumptions

- **Per-file pins, not a cleverer pattern.** A pattern for "the new area minus what the
  reviewer rated higher" isn't expressible in these globs in general. Exact paths are always
  correct, at the cost of more rules when a short high-scoring glob covers many files in a
  hot area. Every pin is marked proposed, so the reviewer sees each one.
- **Pins aren't findings.** They appear in the proposal YAML, not the markdown table, and
  don't change `--fail-on-drift`: they only ever accompany a raise that already fails it.
- **Defaulted:** the pin's score is the reviewed criticality of the file, not the higher of
  reviewed and proposed; a file the reviewer rated above the hot spot keeps the reviewer's
  number.

## Limits and follow-ups

- A file whose name after the area directory is one or two characters (`src/app/a`) is
  shorter than `src/app/**`; its pin can still lose. Not fixed here.
- The opposite shadowing is not fixed: a raise for one file (`reverted`, file hot spot) has
  no effect when a longer reviewed glob (`src/**/a.py` for `src/a.py`) matches it. The
  proposal then says it raised a file it didn't. Worth a check that reports such raises.
- PR #92 adds an equivalent `_tracked` helper for stale rules. Whichever merges second can
  reuse the other's.

## Tests

`tests/test_drift_no_loosening.py`: five cases. Three end-to-end through `detect` fail on
`main` by behaviour (two `0.4 != 0.9/0.8` assertions, one `KeyError` because no pin exists).
Two call `_apply` with the new `files` argument, so on `main` they fail with `TypeError`; the
equal-length case also gives 0.5 instead of 0.9 when called on `main` without the argument,
and the no-pin case documents behaviour `main` already has.
