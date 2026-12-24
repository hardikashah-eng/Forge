# Auto-approval reads the CODEOWNERS file GitHub uses

## Problem

`autoapprove.codeowners_patterns` looked for `CODEOWNERS` at the root first, then
`.github/`, then `docs/`. GitHub looks in `.github/` first, then the root, then `docs/`, and
uses only the first file it finds ("About code owners", docs.github.com). In a repository
with both a root and a `.github/` file, auto-approval protected the paths of a file GitHub
ignores and missed the paths GitHub actually requires owners to review. A PR touching
`src/auth/` (owned only in `.github/CODEOWNERS`) qualified for auto-approval.

It also kept its own copy of the parser, which turned GitLab `[Section]` headers into
patterns.

## Change

- `codeowners.LOCATIONS` holds GitHub's order, with a link to the documentation.
- `codeowners_patterns` returns `codeowners.globs` of the first file in that order. The
  function keeps its name and signature. `forge.codeowners` imports nothing, so no cycle.
- `profiling._codeowners` already used this order; it isn't edited here (open PR #72 touches
  `profiling.py`). It can switch to `codeowners.LOCATIONS` later.

## Decisions that change

Only in repositories with more than one CODEOWNERS file:

- Stricter: paths owned in `.github/CODEOWNERS` (or the root file, over `docs/`) are now
  protected, so PRs touching them need a person.
- Looser, to match GitHub: paths owned only in a file GitHub ignores (a root file shadowed
  by `.github/`) are no longer protected by the CODEOWNERS rule. `protected_paths` still
  applies to them.

Repositories with one CODEOWNERS file get the same patterns as before, except that GitLab
section headers no longer become literal patterns.

## Trade-offs

Using the union of every file would only ever be stricter, but it would hold PRs on paths no
code owner reviews on GitHub, and `agreement` would grade those as unnecessary holds.
