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
| Symlink to an absolute path or out of the tree | the whole export refused (`tarfile` error), so no scorecard | a plain file holding the link's target text (see below) |
| Submodule | an empty folder | same |
| File names that aren't UTF-8 | decoded with `surrogateescape` | same |
| Unknown revision | `GitError` | same |

On Forge's own `main` the old and new exports are identical, contents and modes.

## Symlinks that lead out of the tree

A committed link such as `host -> /etc/hostname` or `link -> ../outside` made `forge score` crash on `main`: tar's `data` filter raised, the export failed, and the gate wrote no scorecard. The first version of this change kept the refusal as a `GitError`, which still failed the run.

Now such a link is written as a **regular file (0644) whose contents are the link's target text**, which is what git itself checks out with `core.symlinks=false`. A link escapes when its target is absolute (even one that happens to point inside the export) or when it resolves outside the export root, through other links too. All links are made first, then checked; every escaping link found in a pass is replaced, and the remaining links are checked again until a pass finds none, because replacing one link can change where another resolves (`x -> ../elsewhere/a/b` plus `back -> x/../../../tree` is inside only while `x` is a link). Links that stay inside the tree stay links. The result is the same whatever order git lists the links in.

Trade-offs:

- **No escaping link is ever created in the export**, so no check, tool or test can read or write through one. Resolution uses `os.path.realpath`, which treats missing parts lexically; where it and the kernel differ, the kernel fails the lookup (`ENOENT`, `ENOTDIR`, `ELOOP`), so nothing outside is reached.
- **Such a file is scored as its target text.** A link named like source (`src/up.py -> ../../outside.py`) is a changed file whose text is a path: Python parsers report it as unparsable (partial evidence), and mypy's syntax error makes Compliance's typecheck a check that couldn't run, so the default `on_check_error: block` blocks the PR with a reason that names the file. That fails closed and is visible, instead of crashing with no scorecard; a repo that links source to a path outside itself needs a review either way. Links with other names (`host`, docs) score as before: not at all.
- **The scored text differs from a checkout with symlinks on**, where the file would be whatever the target is on that machine. That is deliberate: the target is not part of the commit, and the export depends only on the commit.

## Trade-offs and assumptions

- **Line-ending, `ident` and filter attributes no longer apply either.** `git archive` converted files for `eol=crlf`, expanded `$Id$` and ran filter drivers (Git LFS's smudge, when installed where Forge runs). The export is now the committed blob: the same bytes `git diff` numbers the lines of, and the same on every machine whatever its `core.autocrlf` or installed filters. An LFS-tracked file is now its pointer text, not its content, and no download happens during scoring. Chosen because it makes the trees depend only on the commit, as the MCP server's docstring already promises.
- Directories are made with the process umask (archive's were 0755 after the filter); files keep explicit modes.
- `qualify.py` still pipes `git archive` into `tar` for the qualification judge's tree; it has the same export-rule exposure and is left for its own change.

## Tests

`tests/test_export_attributes.py`, 16 cases. Against `main`'s `gitutil.py`, 12 fail: the five export-rule cases (file, folder, `export-subst`, the scoring context, Complexity), the deliberate line-ending change, and six symlink cases, where `main` raises `tarfile` errors: an absolute link, a `../` link and a chain of two in-tree links that escapes each become a file of their target text; an in-tree link stays a link beside an escaping one; a link that is inside only through an escaping link is replaced in the second pass; and `forge score` completes on a PR that adds an absolute link and an escaping `.py` link. The other 4 (modes and links, non-UTF-8 names, submodules, unknown revision) pass on both and pin the behaviour that was kept.

## What can move

Scores, gates, items and fingerprints change only for revisions whose trees differ between the two exports: trees with `export-ignore` or `export-subst` rules (files reappear or keep their committed text), with symlinks out of the tree (scored instead of crashing), with `eol`/`text` conversion or `ident` attributes, or with filtered (LFS) files where a filter is installed. Every dimension can move for those, as can test integrity, test bypass, `forge tests run` evidence and which policy applies. Other repos export the same bytes as before.
