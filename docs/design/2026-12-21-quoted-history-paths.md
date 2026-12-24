# History, calibration and qualification read paths as they are on disk

Status: **built**. December 21, 2026. Bug fix; no locked spec changes.

## The bug

Five modules list changed files by reading git's output line by line:

| Module | Command | What it feeds |
|---|---|---|
| `backtest._changes_code` | `git diff --name-only` | which merged PRs the backtest scores |
| `baseline.score_project` | `git diff --name-only` | which PRs the open-source baseline scores |
| `outcomes._changed` | `git diff --name-only` | the files each PR touched, for outcome labels |
| `qualify.run_case` | `git diff --name-only` | `changed_files` in a qualification report, and whether a patch is saved |
| `profiling._history`, `profiling.scan` | `git log --name-only`, `git ls-tree --name-only` | per-file commit, churn and bug-fix counts for `scan-repo` / `propose-profile` |

With git's default `core.quotePath=true`, those commands C-quote any path that holds a byte above 0x7F, a double quote, a backslash or a control character. `src/pkg/calç.py` came back as the literal string `"src/pkg/cal\303\247.py"`, quotes included. It ends in `.py"`, so:

- the backtest and baseline skipped a PR whose only code change was in such a file;
- outcomes and qualification recorded a name that is not on disk;
- profiling dropped the file from the scan altogether (the tree listing didn't end in `.py`), so its history never reached a proposed risk profile.

PR #71 fixes the same bug in `gitutil.changed_files` / `deleted_files`, which feed the gate. This change covers the history side.

## The fix

Every one of those commands now runs with `-z`, which turns quoting off and separates paths with NUL. A new leaf module, `forge/gitpaths.py`, reads that output:

- `split_paths(raw)` splits on NUL and drops empty entries;
- `log_records(raw)` reads `git log -z --name-only --format=<sep>...`: per commit, the header up to the first NUL and the NUL-separated paths after it.

`gitpaths` imports nothing from Forge, so it adds no import cycle. It doesn't reuse #71's private `gitutil._paths`, which isn't on `main` and sorts its output.

Two call sites moved into small private helpers so they can be tested without a clone or a sandbox: `baseline._changes_code` and `qualify._changed`. `outcomes._changed` inlines the one-line split instead of importing `gitpaths`, because open PRs #47 and #55 both edit `outcomes.py`'s import block; the only hunk here is inside `_changed`.

## Tests

`tests/test_history_paths.py` builds tiny repos with `calç.py`, `q"t.py` and `b\s.py` and checks each call site sees them. All but the two `gitpaths` unit tests fail on `main` (the backtest, outcomes and profiling ones by returning the quoted name or nothing; the baseline and qualify ones because their helpers are new).

## Trade-offs and assumptions

- Paths are decoded with Python's default text decoding, as before. A name that isn't valid UTF-8 on a UTF-8 system still raises rather than being read.
- `log_records` splits commits on `\x1e`, as `_history` did. A file name containing `\x1e` would still split a record; that was true before and is vanishingly rare.
- `qualify._git` strips its output, so a first path that starts with whitespace would lose it. Unchanged from before.
- `--numstat` readers (`backtest._size`, `baseline._diff_size`, `changeset`, `dimensions/scope`) still read quoted paths, and rename lines (`old => new`) too. They count lines rather than match names by suffix, except `backtest._size`, whose paths go on to churn. They are follow-ups: `-z --numstat` changes the rename format and wants its own tests.
