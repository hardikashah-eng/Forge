# `--numstat` readers read paths as on disk and count renames one way

Status: **built**. December 21, 2026. Bug fix; no locked spec changes.

## The bug

Four places read `git diff --numstat` line by line and split each line on tabs:

| Reader | What the path fed | Effect on `main` |
|---|---|---|
| `backtest._size` | the pathspec for `_churn` (commits touching the PR's files in the 90 days before its base) | churn undercounted |
| `dimensions/scope.py` `Scope._size_ratio` | whether a history commit's file is code (`name.endswith(code_suffixes)`) | history sizes undercounted |
| `baseline._diff_size` | nothing (path discarded) | counts depended on the user's git config |
| `changeset._changed_lines` | nothing (path discarded) | weights depended on the user's git config |

Without `-z`, git C-quotes any path holding a non-ASCII byte, `"` or a backslash (`src/café.py` → `"src/caf\303\251.py"`), and writes a detected rename as `old => new` or `dir/{a => b}/f`. Neither names a file. So `_churn` asked `git log` about files that don't exist and found no commits, and Scope dropped a history commit whose only code change was to such a file, or was a rename like `src/{a.py => b.py}` (it ends in `}`).

Separately, plain `git diff` detects renames or not according to the user's `diff.renames`. With `diff.renames=false` a renamed 300-line file is 600 changed lines; with the default it is only its edits. The changeset's `weighted_mean`, the baseline's sizes and the backtest's size baseline could differ between a laptop and CI. Scope's spec says history "depends only on the commits", which this broke too.

## The fix

A new leaf module, `src/forge/numstat.py` (imports nothing from Forge):

- `diff_args(base, head, renames=...)` builds `diff -z --numstat --find-renames|--no-renames base head`, so rename detection is always pinned.
- `parse(raw)` reads the `-z` records: `added\tremoved\tpath\0`, or for a rename or copy `added\tremoved\t\0old\0new\0`. `-` counts (binary) become `None`; `Change.lines` counts them as 0, as before.

All four readers use it.

## How renames count

- **Backtest, baseline, changeset: `--find-renames`.** A rename is one file, under its new path, with the lines its content changed. That is what git's default already gave, so default-config numbers don't move. For churn, `backtest._size` also returns the rename's **old** path, because that is the name with history before the base (the new path usually has none).
- **Scope history: `--no-renames`.** The PR's own changed lines come from `Context.line_changes` and `gitutil.changed_files`, which both use `--no-renames`: a rename is the old file removed in full plus the new file added in full. History is now measured the same way, so the size ratio compares like with like and no longer depends on `diff.renames`.

## Which scores can move

Only Scope's `size` signal, through code in `dimensions/scope.py` (no spec file changes). Its denominator, the 75th percentile of changed code lines in the last 50 first-parent merges, now includes merges that:

1. changed a code file whose path has a non-ASCII byte, `"` or a backslash (they were dropped);
2. renamed a code file (they counted 0 or only the edits; now the whole file twice, like the PR side).

A larger typical size lowers `size`, which can only raise the Scope score; a repository with fewer than 10 counted merges before may now get a `size` value where it had none, which can move its Scope score either way. Scope gates at `review_below: 60`, so its gate can change, and with it a change set's aggregated Scope. No other dimension reads this code.

Outside the gate: the backtest's `churn` (and so "lift over churn") can rise for PRs touching quoted or renamed files. `lines_changed`, `files_changed`, the baseline's sizes and changeset weights only change for users whose `diff.renames` isn't the default.

## Tests

`tests/test_numstat_paths.py`. On `main`, five fail: the backtest's paths and churn, the `diff.renames=false` sizes, Scope's size with accented history files, and Scope's size with rename history under the default config.

## Trade-offs and assumptions

- `numstat.py` overlaps with `forge.gitpaths`, proposed separately for `-z` name lists. They could be folded into one module once both are on `main`.
- `backtest._size` and `baseline._diff_size` import `numstat` inside the function, to keep their module import blocks untouched while another open change edits those lines. Hoist the imports once that merges.
- The churn pathspec now holds two entries per rename; it is still capped at 200 entries, so a huge rename-heavy PR covers fewer files.
- `diff.renameLimit` still comes from config; above it git stops detecting renames. Not pinned here.
- Paths decode with Python's default text decoding, as before; a name that isn't valid UTF-8 still raises.
