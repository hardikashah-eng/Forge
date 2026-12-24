# Mutation testing on Python files that start with a byte-order mark

Status: **built**. December 24, 2026.

## Problem

A Python file may start with a UTF-8 byte-order mark (BOM, the bytes `EF BB BF`). Python reads it as an encoding mark and imports the file normally, so its tests run as usual. But `forge mutate` read the file as text (the BOM becomes the character U+FEFF) and handed that text to `ast.parse`, which rejects it as "invalid non-printable character". `mutants_for` caught the error and returned no mutants, and `function_body_lines` returned no lines.

What a user saw:

- A PR whose only changed Python file has a BOM got **"not measured: no changed Python lines to mutate"** on the scorecard, though it changed Python lines.
- In a PR with other changed files, the BOM file was silently left out: the mutation score, the survivor table, `files` and `lines` covered only the other files, and a new test that only catches mutants in the BOM file was listed under "New tests that caught no mutant".

## Fix

All four places that parse, compile or edit the source in `src/forge/mutation.py` split off a leading BOM first (`_split_bom`):

- `mutants_for` parses and takes byte offsets from the source without the BOM, so mutant lines and columns are counted the way Python counts them (column 0 on line 1 is the first byte after the BOM).
- `apply` edits the source without the BOM and puts the BOM back in front, so the mutant lands on the same code it was found in and the file written for the test run still starts with its BOM.
- `_compiles` (the check that drops mutants that don't compile) and `function_body_lines` (coverage-based test selection) compile and parse the source without the BOM.

Only one leading BOM is removed, as Python's tokenizer does. Files without a BOM are unchanged byte for byte.

## What can change

- `forge mutate` evidence (`MutationEvidence`) for PRs that change a Python file starting with a BOM: those files now get mutants, so `status`, `score`, `mutants`, `files`, `lines`, `new_tests_killing_nothing` and the evidence fingerprint can change, and the scorecard's informational mutation section with them. The MCP mutation tool reports the same evidence.
- Nothing else. Mutation evidence is never part of a score, the gate or the scorecard fingerprint.

## Trade-offs and assumptions

- Mutant columns on line 1 of a BOM file exclude the BOM (as in Python's own `ast` and tracebacks), not the raw file's byte offset. `apply` is the only consumer of columns and accounts for it.
- A file with a BOM in the middle, or a second BOM, is left as is: Python itself rejects those, and so does the parse here.
- The shared `pyast.parse` helper used by the scoring dimensions, and `fluffgroups`, have the same blind spot. Each is changed in a PR of its own; this change touches neither, so the three merge in any order.
