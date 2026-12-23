# A standards language is a name, not a path

## Problem

`standards.load(language)` and `standards.with_override(language, …)` build file paths
from `language` (`standards/<language>.yaml`, `.forge/standards/<language>.yaml`). The
MCP tool `list_standards(language=…)` passes the caller's string straight through. On
`main`:

- `list_standards(language="cobol")` raises a raw `FileNotFoundError` naming a local path.
- `list_standards(language="/some/dir/file")` or `"../../…/file"` reads `file.yaml` from
  anywhere the server can read. Because `Standards` allows extra keys, any top-level key in
  that file comes back in the tool's answer.

## Change

- `standards._default_bytes` (used by `load` and `with_override`) refuses a language that
  isn't in `available_languages()` with a `ValueError` naming the known languages. No path
  is built from an unknown name.
- `list_standards` checks the name first and returns `{"error": …}`, the same shape
  `explain_score` and `get_formula` use for an unknown dimension.

## What can move

Nothing for shipped languages: every caller in `forge` (the scorer context,
`list_languages`, `adopt`) passes names from `available_languages()` or from the linter
parsers, which only emit shipped languages. Scores, gates and scorecards don't change.
Only `list_standards` with an unknown or path-shaped language changes: an error answer
instead of an exception or another file's contents.

## Trade-offs

- `ValueError` rather than a new exception class: no new public symbol, and callers
  outside the MCP tool never pass user text.
- `available_languages()` lists a directory on each `load`; there are five files and
  `load` runs a handful of times per score.
