# CODEOWNERS: an escaped space is part of the path

**Status:** proposed · **Area:** CODEOWNERS parsing (`src/forge/codeowners.py`)

## Problem

CODEOWNERS writes a path with a space as `My\ Folder/`: the backslash escapes the space.
`codeowners.globs` split each line on any whitespace, so `/My\ Folder/ @team` became the
path `/My\` and the owners `Folder/` and `@team`. The glob `My\` matches no file, so every
file under `My Folder/` was treated as unowned:

- `forge scan-repo` and `forge propose-profile` (`profiling.scan`) left the `owned` signal
  off for those files, so the proposed risk profile rated them lower than owned code.
- `forge detect-drift` reads the same scan, so it missed the same owners.
- Once #96 merges, auto-approval reads `codeowners.globs` too (`codeowners_protected`), and
  a PR touching `My Folder/` could be auto-approved although the folder has an owner.

## Change

A new `codeowners.fields(line)` splits a line on whitespace except a space escaped with a
backslash, and turns `\ ` back into a space. `globs` uses it for both the owner count and
the path. Nothing else in the parsing changes.

## What can move

- `forge scan-repo` / `propose-profile`: files in owned folders whose CODEOWNERS path
  escapes a space now have `owned: true`, which raises their criticality estimate and can
  change area ratings and outliers in the proposal.
- `forge detect-drift`: drift for those files is judged with the owner signal on.
- After #96: auto-approval refuses PRs that touch such folders ("touches protected
  paths"). On `main` before #96, `autoapprove.codeowners_patterns` keeps its own copy of
  the parser and is not fixed by this change.
- No scorecard dimension, spec or gate reads CODEOWNERS, so no score moves.
- Files without escaped spaces in their CODEOWNERS paths: no change.

## Trade-offs and assumptions

- Only an escaped space is handled. An escaped tab, or `\#` for a path starting with `#`
  (GitLab supports it, GitHub documents that it does not work), is left as before.
- The split uses a NUL placeholder; a CODEOWNERS line holding a NUL byte is not a real
  case.
- A line whose only field is an escaped path (`My\ Folder/`) now has no owner and is
  skipped, as an unescaped path with no owner already was.
