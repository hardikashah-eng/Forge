# propose-standards table: cells under the right headers

Status: **built**. December 24, 2026. Bug fix; no locked spec changes, no score or gate changes.

## Problem

`forge propose-standards` prints a Markdown table to stderr (`Language | Setting | Value | Source | Status`) so a person can review what was adopted from the repo's linter configs. Two things put text in the wrong column:

1. **Config files that weren't read** (`not-read`, `malformed`) were written as `| | path | status | linter | note |`: the path landed under *Setting*, the status under *Value*, the linter under *Source* and the note under *Status*. A reader scanning the Status column saw "ruff uses .ruff.toml first" and the word `not-read` under Value.
2. **Free text wasn't escaped.** GitHub's table parser ends a cell at every `|`, even inside backticks, and a line break ends the row. Linter values often hold `|`: a clang-tidy `readability-identifier-naming.*IgnoredRegexp` such as `^(tmp|idx)$`, or an ESLint `naming-convention` regex. Such a row got a sixth cell, the value was cut at the `|`, and everything after it slid one column right (the status was dropped). A backtick in a value closed its code span early; a parser error note with `|` split the Status cell.

When no language had settings, the unread files were printed as bare rows without the header.

## Change

`src/forge/commands/standards.py` only:

- `_cell(text)`: line breaks become spaces, `|` becomes `\|`.
- `_code(text)`: a code span whose fence is one backtick longer than the longest backtick run in the text, padded when the text starts or ends with a backtick; then `_cell`.
- Setting rows use `_code` for setting, value and source. Unread-file rows are `| | (<linter> config) | | <path> | <status>: <note> |`: the path under Source and the status under Status, as for a setting.
- With no settings, the unread files print under the header (nothing is printed when there are none, as before).

Values without `|`, line breaks or backticks render byte for byte as before.

## What can move

Only this stderr table. The proposal YAML, `--json`, the MCP `propose_standards` result, scores, gates and exit codes are unchanged.

## Trade-offs and assumptions

- **A private helper, not a shared module.** Open PR #162 adds `forge.mdtable` with the same rule; it isn't on `main`, so this module keeps its own two small functions. Switching to `mdtable` once both merge is a follow-up.
- **`\|` inside backticks** relies on GFM's table rule (`\|` is unescaped before code spans are read). In a terminal the backslash shows.
- **The note joins the status** (`not-read: …`) rather than taking the empty Value cell, so the Status column always starts with a status word.
- **Empty values now render as an empty cell** rather than an empty pair of backticks.
- The 60-character cut of long values is applied before escaping, as before; a cut value isn't marked as cut.
