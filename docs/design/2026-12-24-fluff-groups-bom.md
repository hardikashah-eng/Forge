# Fluff groups: Python files with a byte order mark

Date: 2026-12-24. Scope: `src/forge/fluffgroups.py` only (`forge fluff-groups`).

## Problem

`Context.read` decodes a file with `read_text(encoding="utf-8")`, which keeps a leading
UTF-8 byte order mark (U+FEFF) in the string. Python itself runs such a file: it drops the
mark when it reads the bytes. But `ast.parse` on a `str` rejects it ("invalid non-printable
character U+FEFF").

`fluffgroups` called `ast.parse` directly in two places:

- `_parse`, used for the head and base text of every changed Python file. A file with a
  mark at head was listed under `not_grouped` as "does not parse at head" (at base: "does
  not parse at base"), so none of its added code was grouped, its imports were never read,
  and a new unit's call sites in it were missed.
- `_check`, the removal test's parse of each file with a group taken out. Once `_parse`
  accepts the file, every group in it would read `does-not-parse`, because the reverted
  text still starts with the mark.

A third, smaller effect: `_File.trivia` strips whitespace from a line, and U+FEFF is not
whitespace, so a comment on line 1 after the mark counted as code.

## Change

A module constant `_BOM = "\ufeff"`. `_parse` and `_check` parse
`text.removeprefix(_BOM)`; `trivia` drops it before stripping. Only a leading mark is
dropped, as Python does; one anywhere else is still a syntax error.

Line numbers don't move: the mark sits on line 1, before any newline, and groups record
line numbers only (no column offsets). Group ids hash unit and function names, so they
don't change either.

## What can change

Only the output of `forge fluff-groups` (Markdown and `--json`) for PRs that touch a
Python file starting with a mark: such files are now grouped instead of listed as not
parsing, and their groups' `removal` reads `parses` when it does. No score, dimension,
gate or Compliance finding reads fluff groups (`test_grouping_changes_no_score` checks
that), so none of them move.

## Not changed here

- `pyast.parse` has the same problem; open PR #192 handles it separately.
- `mutation.mutants_for` and `mutation.function_body_lines` also call `ast.parse` directly,
  so a marked file gets no mutants. Fixing that needs care: mutant byte offsets come from
  `source.encode("utf-8")`, so dropping the mark would shift line-1 offsets by three
  bytes. Left for its own change.
