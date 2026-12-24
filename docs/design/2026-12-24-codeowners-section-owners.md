# CODEOWNERS: GitLab section default owners

Status: **built** (bug fix). December 24, 2026. No locked spec, score, gate or fingerprint changes.

## The problem

GitLab lets a CODEOWNERS section heading name default owners. An entry in that section with no owners of its own is owned by them:

```text
[Documentation] @docs-team
docs/
README.md

^[Frontend] @fe-team
web/
```

Here `docs/`, `README.md` and `web/` all have code owners. `forge.codeowners.globs` read each line on its own: an entry with fewer than two fields has "no owner", so it skipped all three. It also read the optional heading `^[Frontend] @fe-team` as a path pattern (`**/^[Frontend]`), since only headings that start with `[` were recognised.

`codeowners.globs` feeds the `owned` signal of `forge scan-repo`, `forge propose-profile`, `forge detect-drift` and the `scan_repo` / `propose_profile` / `detect_drift` MCP tools. In a GitLab repository that uses section defaults, files owned that way were reported as not covered by CODEOWNERS, so the drafted risk profile rated them lower than the same files owned line by line.

## The fix

`globs` now reads the file through `_with_section_owners`, which:

- recognises a heading as `[Name]`, optionally preceded by `^` (optional section) and followed by `[N]` (required approvals), then nothing or whitespace and the default owners;
- writes the current section's default owners onto each entry that names exactly one field (a path and no owner);
- resets the defaults at every heading, so a heading without owners ends them;
- leaves headings out of the patterns.

Entries outside any section, entries in a section without default owners, and entries that name their own owners are read exactly as before. A line that starts with `[` but isn't a well-formed heading (`[Docs]docs/ @x`, `[Docs][two] @x`) sets no default and is still skipped.

## What can change

- `forge scan-repo` / `propose-profile`: files covered only through a section's default owners now show `owned: true`, get the CODEOWNERS weight (0.10) in their drafted criticality, and their area's reason says "covered by CODEOWNERS".
- `forge detect-drift`: the fresh draft it compares with can be higher for those files, so it may propose raises it didn't before (and exit 1 with `--fail-on-drift`). It can't propose fewer raises, except for a file under a directory literally named like an optional heading (`^[Frontend]`), which the old code wrongly counted as owned.
- No score, gate, fingerprint, scorecard or posted comment changes. Auto-approval reads CODEOWNERS with its own parser in `autoapprove.py`, which this change doesn't touch.

## Trade-offs and assumptions

- **GitLab semantics in every file.** The rule applies to any CODEOWNERS file, not only GitLab ones. GitHub and Bitbucket don't have sections, and a GitHub file with a `[Name] @owner` line is already invalid there, so no valid GitHub file reads differently.
- **Escaped spaces.** An entry counts as owner-less when it has one field after `\ ` (an escaped space) is taken as part of the path, matching open PR #122's reading of `My\ Folder/`.
- **More owned, never less.** Every pattern the old code produced is still produced, apart from the optional heading read as a path.

## Limits and follow-ups

- `autoapprove.codeowners_patterns` has its own copy of the parser with the same gap: in a GitLab repository, a path owned only through a section default isn't treated as protected by `codeowners_protected`. Fixing it means editing `autoapprove.py` (or having it call `codeowners.globs`); left for a separate, reviewed change.
- GitLab exclusion entries (`!path`) aren't read; they would only make fewer paths owned.

## Tests

`tests/test_codeowners_sections.py`, 11 cases. On `main`, 5 fail: section defaults are ignored, the optional heading becomes a pattern, a section named `C#` loses its owners and `profiling.scan` marks a section-owned file as not owned. The other 6 pin behaviour that stays the same (sections without defaults, GitHub files, malformed headings).
