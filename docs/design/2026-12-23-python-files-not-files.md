# Paths named `*.py` that aren't files no longer stop the score

Status: **built** (bug fix). December 23, 2026.

No locked spec changes. No formula, weight, threshold or gate rule changes.

## Problem

Five dimensions read every Python file in an exported tree to find references, modules or clones:

| Dimension | Where | Tree |
|---|---|---|
| Risk | `_references` (fan-in, test gap) | head |
| Breaks | `_references` (who calls a changed public function) | head |
| Scope | the references loop for new functions | head |
| Reusability | `_clones`, `_shared_api` (head), `_reimplemented` (base) | head, base |
| Structure | `_modules` (import graph) | head, base |

Each did `sorted(tree.rglob("*.py"))` and read every result. `rglob` matches names, not file types, so it also yields:

- a **directory** named `x.py`, such as a vendored project (`vendor/hyper.py/`);
- a committed **symlink to a directory** (`alias.py -> pkg`);
- a committed **symlink to nothing** (`gone.py -> missing.py`).

Reading one raised `IsADirectoryError` or `FileNotFoundError`, and `forge score` ended in a traceback with exit code 1. In the gate workflow (which runs it with `--fail-on never`) the score step fails and writes no scorecard, so nothing on the PR says which dimension or file was the problem. A repository with such a directory anywhere in its tree couldn't be scored at all, on any PR, even one that never touched it.

Reproduced on `main` with `forge score --base main --head pr` on a small repository: the Risk dimension raised `IsADirectoryError` for a directory named `odd.py` already on the base branch, and `FileNotFoundError` for a dangling `gone.py` link the PR added.

## Change

`pyast.python_files(tree)` returns the sorted `*.py` paths under `tree` for which `Path.is_file()` is true. The seven loops call it in place of `sorted(tree.rglob("*.py"))`. `is_file()` follows symlinks, so a link to a file inside the tree is read as before; directories and dangling links are left out.

## What can move

- A tree that scored before scores the same: for it, `python_files` returns exactly the list the loops built before, in the same order.
- A tree that crashed before now gets a scorecard. The skipped entries hold no Python source, so they add no references, modules or clones.
- Changed files are not affected: they are read through `Context.read`, not this listing. A changed dangling `*.py` link still reaches the language runner, as before.

## Trade-offs and assumptions

- **Skip, don't report.** A directory named `x.py` isn't a defect, and a dangling link has no content to check, so neither gets an item on the scorecard. Saying nothing keeps scorecards unchanged for every tree that scored before.
- **One shared helper in `pyast`.** All five modules already import `pyast`, so no import lines change in files with many open PRs.
- **Symlinks that leave the tree** are out of scope: `gitutil.export_tree` refuses them before any dimension runs. That's a separate crash, which belongs with the export rewrite in #164.

## Tests

`tests/test_python_files.py`: for each of the five dimensions, a directory named `hyper.py` on the base branch (the score must match the same repository without it), a dangling `*.py` link and a `*.py` link to a directory; plus a unit test of `python_files`. 14 of the 16 fail on `main`. The two that pass are Breaks with the PR's own link: Breaks skips the PR's changed files before reading them.
