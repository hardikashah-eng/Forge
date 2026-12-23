# Reusability: moved code isn't re-implemented

**Status:** fix, no spec change. **Dimension:** Reusability (`reimplemented` signal).

## Problem

`reimplemented` counts new functions that are at least 85% similar to a function at the base. It compared them with every function in the base tree, including functions the PR deletes. Forge diffs with `--no-renames`, so a moved file is a delete plus an add, and every function in it is "new". So:

- moving `src/pkg/stats.py` to `src/pkg/tables.py` reported `summarize re-implements src/pkg/stats.py::summarize (100% similar)` for each function, although `stats.py` no longer exists;
- the same happened for a function moved to another file, or renamed in place.

Two moved functions reach the signal's `bad` value (2), costing 35 points. A pure move of an untested module scored 45 and went to **review**; it scores 80 and passes after this fix.

## Why this is a bug and not the spec

The locked spec ([reusability.v2](../../spec/scoring/reusability.v2.md)) says Reusability measures "whether the PR reuses what the codebase already has, instead of copying or re-implementing it", and `docs/scoring.md` describes the signal as re-implementing "an existing repo function". A function the PR deletes is no longer there to reuse: the PR moved it, it didn't copy it. The `clones` signal already works this way, comparing only with the head tree. Compliance's spec makes the same point for findings: "moved code isn't new".

## Change

Before matching, `reimplemented` drops base functions that the head no longer has: for each changed or deleted file, the base functions whose qualified name is missing from the head version of that file. Files the PR doesn't change keep all their functions. This applies to Python (`_gone_python`) and to Go, Rust, TypeScript and C++ (`_gone_other`).

If a head file can't be parsed, nothing is assumed gone from it, so matching works as before.

## What can move

- Reusability's `reimplemented` raw value, its items, the Reusability score and its review gate. They change only for PRs that delete, move or rename functions. Results for any other PR are identical.
- No other dimension reads these values.

## Trade-offs and limits

- A PR that deletes a function and adds a near-copy elsewhere counts as a move. That's the same code in a new place, so nothing is left to reuse.
- A moved function that was already a near-copy of another function at the base still counts against the copy that stays. The duplicate was there before the PR, but it takes a body-level match between head and deleted functions to recognise the move, and that's left as a follow-up.
- Functions are matched by qualified name, as the rest of the dimension does. C++ overloads that share a name count as one.
