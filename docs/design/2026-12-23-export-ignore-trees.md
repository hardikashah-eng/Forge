# Exported trees ignore `.gitattributes` export rules

Status: **built**. December 23, 2026. A bug fix in `forge.gitutil.export_tree`; no locked spec changes.

## Problem

Every dimension, the test-integrity and test-bypass checks, `forge tests run`, the policy loader and `forge suite-mine` read the base, head and policy trees that `gitutil.export_tree` writes. It wrote them with `git archive` and tar's `data` filter.

`git archive` obeys the archived tree's own `.gitattributes`:

- `export-ignore` leaves the file or folder out of the archive;
- `export-subst` rewrites `$Format:…$` placeholders, which can add lines (`%n`).

So the PR controls what Forge sees. Reproduced on `main` with a two-commit repo: a PR that adds `src/bad.py` (six nested `if`s, an untyped function) scores Compliance 90 **BLOCK**, Maintainability 33 REVIEW, Complexity 37; the same PR plus one line, `src/bad.py export-ignore` in `.gitattributes`, scores Compliance 100, Complexity, Maintainability and Readability n/a, and the gate **PASS**: `src/bad.py` was never in the head tree. Ordinary repos are hit too: `/tests export-ignore` and `/.github export-ignore` are common release-tarball settings, and with them the test-integrity and CI-bypass checks saw no tests and no workflows, and a target branch with `/.forge export-ignore` silently scored with the default policy.

## Fix

`export_tree` now writes the tree from git's objects: `git ls-tree -r -z --full-tree <rev>` lists every entry, and one `git cat-file --batch` process streams the blobs, which are written byte for byte. Attributes are never consulted, so neither export rule applies.

What `git archive` plus the `data` filter did is kept:

| | Before | After |
|---|---|---|
| File modes | 0644, or 0755 when executable | same |
| Symlink inside the tree | a symlink | same |
| Symlink to an absolute path or out of the tree | refused (`tarfile` error) | refused (`GitError`), checked once every link exists so a chain of links can't slip past |
| Submodule | an empty folder | same |
| File names that aren't UTF-8 | decoded with `surrogateescape` | same |
| Unknown revision | `GitError` | same |

On Forge's own `main` the old and new exports are identical, contents and modes.

## Trade-offs and assumptions

- **Line-ending, `ident` and filter attributes no longer apply either.** `git archive` converted files for `eol=crlf`, expanded `$Id$` and ran filter drivers (Git LFS's smudge, when installed where Forge runs). The export is now the committed blob: the same bytes `git diff` numbers the lines of, and the same on every machine whatever its `core.autocrlf` or installed filters. An LFS-tracked file is now its pointer text, not its content, and no download happens during scoring. Chosen because it makes the trees depend only on the commit, as the MCP server's docstring already promises.
- A symlink out of the tree still fails the export, now with a `GitError` that names the link instead of a `tarfile` traceback. Making such links harmless instead of refusing the tree is a separate change.
- Directories are made with the process umask (archive's were 0755 after the filter); files keep explicit modes.
- `qualify.py` still pipes `git archive` into `tar` for the qualification judge's tree; it has the same export-rule exposure and is left for its own change.

## Tests

`tests/test_export_attributes.py`, 13 cases. Against `main`'s `gitutil.py`, 9 fail: the five export-rule cases (file, folder, `export-subst`, the scoring context, Complexity), the deliberate line-ending change, and the three symlink refusals, which on `main` raise `tarfile` errors instead of `GitError`. The other 4 (modes and links, non-UTF-8 names, submodules, unknown revision) pass on both and pin the behaviour that was kept.

## What can move

Scores, gates, items and fingerprints change only for revisions whose trees differ between the two exports: trees with `export-ignore` or `export-subst` rules (files reappear or keep their committed text), with `eol`/`text` conversion or `ident` attributes, or with filtered (LFS) files where a filter is installed. Every dimension can move for those, as can test integrity, test bypass, `forge tests run` evidence and which policy applies. Other repos export the same bytes as before.
