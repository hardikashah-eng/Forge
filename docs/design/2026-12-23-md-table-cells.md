# Table cells in PR comments that survive `|`, line breaks and backticks

Status: **built**. December 23, 2026. Bug fix; no locked spec, score, gate or fingerprint changes.

## Problem

Four tables that Forge posts on pull requests put names and paths into cells as they are:

| Table | Where it shows | Cells that took raw text |
|---|---|---|
| Provenance (`provenance.markdown`) | scorecard, so the `forge post` comment | file path |
| Mutation survivors (`mutation.markdown`) | scorecard, so the `forge post` comment | file path; the original and replacement code |
| Change-set verdict (`changeset.markdown`) | `forge changeset` comment | member names (in the header row too), member repo |
| Linked merge (`linked_merge.markdown`) | comment on every member PR | member name, PR label, blockers (CI check names, reviewer logins) |

In GitHub's tables a `|` ends a cell even inside backticks, and a line break ends the row. So a file named `docs/a|b.md` pushed its AI/Mixed/Human/Unknown counts one column to the right (GitHub drops the extra cell, so the Unknown count vanished); a member named `api|v2` gave the change-set table one more header cell than delimiter cells, which GitHub won't render as a table at all; a CI check named `build | linux` cut the linked-merge Blocking cell short; and a check name with a line break split the row and leaked the rest below the table. A backtick in a path or in mutated code closed the code span early.

`report.py` (the compliance, explain, scorecard and advisory tables) has the same problem; open PR #76 fixes it there with a private `_cell` helper, so this change leaves `report.py` alone.

## Change

- New module `src/forge/mdtable.py` with two functions:
  - `cell(text)`: line breaks become spaces and every `|` becomes `\|` (the same rule as #76's `_cell`).
  - `code(text)`: `cell(text)` inside a code span whose fence is one backtick longer than the longest backtick run in the text, padded with a space where the text starts or ends with a backtick.
- `provenance.markdown`: the File cell uses `code(path)`. The import is inside the function, because open PR #74 adds an import at the spot where a top-level one would go.
- `mutation.markdown`: the Where cell and both sides of the Change cell use `code(...)`; the operator uses `cell(...)`.
- `changeset.markdown`: member names (header and Member column) and the Repo cell use `cell(...)`.
- `linked_merge.markdown`: Member, PR and Blocking cells use `cell(...)`.

Tests: `tests/test_md_table_cells.py`, 16 cases. The 7 that render the four tables fail against `main`'s versions of those modules (run with `mdtable.py` present); the 9 helper cases test the new module. On `main` itself the file doesn't import, since `forge.mdtable` doesn't exist there.

## What can change

Only Markdown text. No score, gate, fingerprint, JSON output or exit code changes. Rows whose values hold no `|`, line break or backtick (and don't both start and end with a space) render exactly as before, byte for byte.

## Trade-offs and assumptions

- **A shared module, not one helper per file.** Four modules need the same rule, and none of the existing shared places is free of open PRs (`report.py` is in #76). A new module touches nothing an open PR edits. #76's private `_cell` can switch to `mdtable.cell` later in a small PR of its own; until then the two helpers apply the same rule.
- **`\|` inside backticks.** GitHub's table parser turns `\|` back into `|` before it reads code spans, so the path still reads `a|b.py`. A renderer that doesn't follow GFM's table rule may show the backslash.
- **Line breaks become spaces, not `<br>`.** `<br>` shows literally inside code spans, and JSON outputs keep the original text.
- **Assumed GFM's escape rule is `\|` only.** A value with a backslash right before a `|` (rare in paths) loses that backslash in a plain cell; the row still holds.

## Limits and follow-ups

- Text outside tables (headlines, the provenance "Agents:" line, problem lists) isn't changed: a `|` there is harmless, and a line break only adds a line.
- Other tables (`forge proof`, `backtest`, `calibrate`, `qualify`, `baseline`, `fluffgroups`, `cli_agents`, and `drift`/`standards`/`profile`, which open PR #161 edits) print to the terminal or report files, not to PR comments. They can adopt `mdtable` in later PRs once their open PRs merge.
