# Which copy of a repeated finding is new

Status: **built**. December 24, 2026. No locked spec changes.

## Problem

`findings.split_new` matches head findings to base findings as a multiset on `Finding.key()`, which leaves line numbers out so moved code still matches. When a key has more copies at the head than at the base, it walked the head copies in line order and called the *earliest* ones existing.

That breaks when a PR adds a copy of an existing finding **above** the old one. Example: the base has `return "forge"` in an `int` function on line 2; the PR adds another such function at the top, so the old line moves to 16. Main reported the new finding on line 16, the old code, and called line 2 (the PR's code) pre-existing. The count was right (one new finding), so the score was right, but the PR comment and the check annotation pointed at a line the PR didn't write.

## Fix

- `split_new(base, head, line_map=None)` takes an optional map from a base `(path, line)` to the head line that unchanged source line moved to (`None` if it changed or went).
- For keys with more copies at the head than at the base, a head copy sitting where a base copy moved to is claimed as existing first. Whatever the map can't place pairs up in line order, as before.
- `forge.linemap.build(base_root, head_root)` builds that map from the two exported trees with `difflib.SequenceMatcher`, one file at a time and only when asked.
- `compliance._score_language` passes the map. Nothing else calls `split_new`.

## What can move

- **Changes:** the `line` of a Compliance `new` finding, so where its PR comment and annotation land, in PRs that add a copy of an existing finding above or between old copies.
- **Unchanged:** how many findings are new or pre-existing for each key, the tier totals, the Compliance score and the gate. With `policy.repeats`, the discounted copy of the same rule can be a different line, but the points add up the same, because copies of one key share one penalty.
- The map is only asked when a key has more copies at the head than at the base, so most PRs never diff a file for it.

## Trade-offs

- difflib's matching can differ from git's diff for the same file. Both only map lines they consider unchanged, so a mismatch falls back to line order, which is the old behaviour.
- If the old copy's own line was edited (for example re-indented), the map can't place it and line order decides, as before.
- A very large file with a repeated finding is diffed once in Python. `autojunk=False` keeps the result exact, at some cost on huge files.
