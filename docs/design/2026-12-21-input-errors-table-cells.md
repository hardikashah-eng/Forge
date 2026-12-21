# Bad revisions as input errors; table cells that survive odd text

Status: **built**. December 21, 2026. Bug fix; no locked spec, score, gate or fingerprint changes.

## Problem

1. `forge check` and `forge score` turn a revision git can't resolve into one line on stderr and exit 2. `forge explain` and `forge tests run` didn't catch `GitError`, so a typo in `--base` printed a Python traceback and exited 1, the code that means "the gate tripped". A CI step that treats 1 as BLOCK and 2 as "broken input" reported the wrong thing. `forge explain`'s "unknown dimension" message also went to stdout, mixed into output meant for a PR comment or a pipe.
2. The Markdown renderers escaped `|` in messages only. In GitHub's tables a `|` ends a cell even inside backticks, so a file named `a|b.py`, a rule id or an advisory SARIF tool name with a `|` shifted every later cell in that row. A line break in a message or reason ended the row, and the rest leaked out of the table as stray text.

## Change

- `cli.py`: a small `_input_errors(run, args)` wrapper catches `GitError`, prints `forge: <git's message>` on stderr and returns 2. `main()` calls `_explain` and `_tests_run` through it. The unknown-dimension message goes to stderr.
- `report.py`: one `_cell(text)` helper joins lines with a space and escapes `|` as `\|`. It's applied to every free-text field that reaches a table cell: Compliance paths, codes, rule ids and messages; explain items' paths and messages; the scorecard's "Why"; advisory tool names, paths, rule ids and messages.

Tests: `tests/test_input_errors.py` (all six fail on `main`).

## Trade-offs and assumptions

- **Wrapper at the call site, not inside the functions.** Wrapping `_tests_run`'s body would re-indent lines that an open PR (#52, sandbox network isolation) edits. Wrapping in `main()` keeps the change to two dispatch lines and catches the same errors, since nothing else calls these functions.
- **Exit 2 for every `GitError`, not only rev-parse.** A missing merge base or an unreadable tree is also bad input from the caller's point of view, and `check`/`score` already treat it that way.
- **Line breaks become spaces, not `<br>`.** `<br>` would show literally inside code spans (paths) and some renderers strip HTML. A message loses its line structure in the table; the JSON output keeps it.
- **`\|` inside backticks.** GitHub's table parser removes the backslash before parsing the code span, so the path still reads `a|b.py`. Other Markdown renderers that don't follow GFM's table rule may show the backslash.

## Limits and follow-ups

- A backtick inside a path still closes the code span early (the row stays intact; only the formatting is off).
- `changeset.markdown` and other modules that build their own tables weren't changed here.
- The README has no exit-code table; `0` pass, `1` gate tripped, `2` bad input is the convention the commands follow. Documenting it is a separate docs change.
