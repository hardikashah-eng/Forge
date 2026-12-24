# Provenance: a submodule is left out, not a crash

**Status:** proposed · **Area:** provenance (`src/forge/provenance.py`)

## Problem

`provenance.attribute` takes every path in `git diff -U0 base head` that has added lines and
runs `git blame` on those lines at the head. A submodule (a gitlink, mode `160000`) shows in
that diff as one added line, `+Subproject commit <sha>`, so it went to `git blame` too. At a
gitlink there is no file, so blame exits 128 and the `CalledProcessError` was never caught.

Every PR that adds a submodule or moves one to another commit (a routine dependency bump)
therefore broke provenance:

- `forge score --provenance` (or `--agent-trace`) printed the scorecard, then a traceback,
  and exited 1, the exit code for a blocked gate, so CI could read it as a gate result;
- the `provenance_report` MCP tool returned an error instead of a report.

## Change

`attribute` now takes its files from a new private helper, `_file_lines(repo, base, head)`:
the added lines from `_added_lines`, minus the head's submodules, read once with
`git ls-tree -r -z <head>` (entries of mode `160000`). Everything else is unchanged: the
lines of ordinary files, symlinks included, are blamed and attributed as before.

The helper reads git's output as bytes and decodes paths as UTF-8 with replacement, so a
non-UTF-8 file name elsewhere in the tree can't raise a new error. Keeping the filter out of
`attribute` leaves that function's complexity as it was.

## What can move

- `forge score --provenance` / `--agent-trace`: on a PR that adds or bumps a submodule, the
  command now exits with the gate's real exit code and prints the Provenance section, which
  leaves the submodule out of its line counts and file table.
- MCP `provenance_report`: returns a report for those PRs instead of an error.
- No score, gate, fingerprint or spec changes: provenance is shown, never scored.
- PRs without submodule changes: no change.

## Trade-offs and assumptions

- A submodule bump is not counted as an added line, not even as *unknown*. Nobody wrote it in
  this repository, and counting it would only add a line no record can ever attribute.
- The submodule is left out without a note on the scorecard; the Provenance section counts
  lines people or agents wrote, and a pointer to another repository isn't one.
- One `ls-tree` of the whole head tree per call. That is one git process, cheaper than the
  blame calls that follow.
- Paths are compared as `_added_lines` reports them. A submodule whose name git quotes in a
  diff (non-ASCII, or with a quote or control character) is not matched here; reading quoted names is a
  separate change (open PR #131) and applies to every path, not just submodules.

## Tests

`tests/test_provenance_submodules.py`, 4 cases, all failing on `main` with the blame error:
an added submodule beside ordinary added lines, a bump on its own, `forge score --provenance`
end to end, and the MCP tool.
