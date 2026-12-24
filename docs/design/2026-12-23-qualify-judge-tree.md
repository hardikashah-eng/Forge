# The qualification judge's tree ignores export rules and filters

Status: **built**. December 23, 2026. A bug fix in `forge.qualify`; no locked spec changes.

## Problem

`forge agent qualify` runs each case's hidden check in a fresh tree of the agent's commit. `_judge_check` made that tree by piping `git archive <head>` into the `tar` CLI. `git archive` reads attributes from the archived tree's `.gitattributes` and from the case repo's `.git/info/attributes`. It also runs filter drivers set in that repo's `.git/config`. So the tree the check ran on could differ from the commit whose patch Forge keeps and scores:

- `export-ignore` left files out. A repo with the common `/tests export-ignore` lost its test helpers, so a correct change failed its hidden check.
- `export-subst` rewrote `$Format:…$` placeholders. `%n%s` turns into a newline plus the commit subject, which the agent writes. That puts code into the judged tree that never shows in the patch.
- The agent works inside the case repo, so it can write `.git/info/attributes` and `.git/config`. Neither file is committed, and neither shows in the patch or `changed_files`. A `filter=` attribute with a smudge command in the config ran that command as the Forge user while the judge's tree was being written.

Reproduced on `main` with `_judge_check`: a tree with `/tests export-ignore` fails `test -f tests/helpers.py` (exit 1), and so do `src/** export-ignore` in `.git/info/attributes` and an `export-subst` file. A smudge filter in the repo config ran. With the fix, all four checks pass and the filter doesn't run.

## Fix

A new private helper, `qualify._write_tree`, writes the judge's tree from git's objects. `git ls-tree -r -z --full-tree <head>` lists every entry, and a single `git cat-file --batch` process streams the blobs, which are written exactly as committed. No attributes are read and no filters run. The fix lives entirely in `qualify.py` and doesn't depend on #164, which makes the same change in `gitutil.export_tree` for the scored trees.

| | Before (`git archive` and `tar`) | After |
|---|---|---|
| File modes | 0644, or 0755 when executable (with umask 022) | the same, set explicitly |
| Symlinks | written as symlinks | the same, made after every file so no file is written through one |
| Submodule | an empty folder | the same |
| File names that aren't UTF-8 | raw bytes | the same (`surrogateescape`) |
| Entry named `..`, `.git`, or with an absolute path (only in a hand-made tree) | `..`: `tar` skipped it and exited 2, which aborted the run; the others were extracted | a `RuntimeError` for all of them, which aborts the run |
| Hidden files | copied over the tree | the same |

## Trade-offs and assumptions

- **Line-ending, `ident` and filter attributes no longer apply.** The judged files are the committed blobs, the same bytes the kept patch shows. A check that relied on `eol=crlf` conversion, or on an LFS smudge filter installed where Forge runs, now sees LF endings or the LFS pointer text. I chose this because the judge should depend only on the commit, not on the machine or on config the agent wrote.
- Symlinks keep their targets as before, including targets outside the tree. Copying a hidden file through such a link is a separate issue (see below).
- The helper copies about 40 lines of #164's object reader rather than importing it, so the two PRs merge in any order. Once both have merged, `_write_tree` can call `gitutil.export_tree`.

## Tests

`tests/test_qualify_judge_tree.py` has 9 cases. I ran it against `main`'s `qualify.py`: 5 fail there and 4 pass.

- **Fail on `main`:** export-ignore in the tree, export-subst, export-ignore in `.git/info/attributes`, the smudge filter, and one end-to-end `run_case` on a repo with `/tests export-ignore`.
- **Pass on both:** modes, symlinks and submodules; hidden files replacing the agent's copy; non-UTF-8 names; an unknown revision raising an error. These pin the behaviour that was kept.

## What can move

Only qualification results change: `check_exit`, the "hidden check failed" reason, `passed`, the per-set rates, `qualified`, and the report fingerprint. They change only for cases whose judge tree differs between the two methods: repos with `export-ignore`, `export-subst`, `eol`/`text`, `ident` or filter attributes, or agents that write `.git/info/attributes` or filter config. Scorecards, gates and dimension scores don't change, because `scorecard.score` doesn't read this tree.

## Not fixed here

- Other git commands in `run_case` still run with the config the agent wrote. For example, `git add -A` in `_commit_change` runs a clean filter set in `.git/config` and `.git/info/attributes`, as the Forge user and outside the sandbox (checked with plain git, not through `run_case`). This needs a separate hardening change, for example rebuilding `.git/config` and `.git/info` after the agent finishes.
- `shutil.copy2` copies hidden files into the tree after the agent's symlinks are in place. A committed link at a hidden file's path, or at one of its parent folders, that points outside the tree makes the copy write outside the tree.
