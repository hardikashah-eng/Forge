# File names are passed to git as file names, not patterns

Status: **built**. December 22, 2026. No locked spec changes.

## The bug

Forge asks git about one file at a time in four places by putting the file's name after `--`:

| Where | Command | What it feeds |
|---|---|---|
| `Context.line_changes` | `git diff -U0 base head -- <path>` | the changed-line sets every dimension reads (Complexity, Readability, Reusability, Risk, Scope, Security, Maintainability, coverage map, custom dimensions) |
| Risk `_History._subjects` | `git log base -- <path>` | Risk's `bugfix` (365 days) and `churn` (90 days) signals |
| custom dimensions `_history` | `git log base -- <units>` | a custom dimension's `history` metric (bugfix, churn, reverts) |
| `fluffgroups.changes_of` | `git diff -U0 base head -- <path>` | fluff groups' hunks |

Git reads every path after `--` as a **pathspec**, not a file name. So:

- `web/app/[id].ts` (a Next.js dynamic route) also matches `web/app/i.ts` and `web/app/d.ts`. `[`, `*` and `?` are glob characters.
- `:x.py` is read as pathspec magic and means `x.py`; the file named `:x.py` isn't matched at all.

Reproduced on `main`: a PR that adds one line to `web/app/[id].ts` and rewrites `web/app/i.ts` gave `line_changes("web/app/[id].ts") == ({1, 2, 3, 4, 5}, {1})`, the other file's hunks merged in. Risk counted five `fix bug` commits to `src/car/a.py` as bug fixes to `src/car/[a].py` (`bugfix` 5, `churn` 7; really 0 and 2).

`gitutil.changed_files` and `deleted_files` pass no paths, so they were never affected.

## The fix

`gitutil.literal_pathspec(path)` returns `:(literal)<path>`, which turns off globbing and magic for that one path. The four call sites pass their paths through it.

One environment variable needs care. With `GIT_LITERAL_PATHSPECS=1`, git already reads every path literally, and would read `:(literal)` as part of the name, so nothing would match (every changed-line set empty, every history count zero). `literal_pathspec` reads the variable the way git does (true, yes, on or a non-zero number) and returns the path unchanged when it's on. The global `--literal-pathspecs` option was the alternative; it was rejected because git refuses it outright when `GIT_GLOB_PATHSPECS` or `GIT_ICASE_PATHSPECS` is set, which would turn a scoring run into a crash.

`line_changes` rebinds `path` to the literal pathspec before the cache lookup instead of editing the `git diff` call, so this PR stays clear of the lines #74 rewrites. The cache key changes with it; `_hunks` is private and only `line_changes` reads it.

## What can move

Only for PRs that change a file whose name contains `[`, `*`, `?`, or starts with `:`, and only when another file in the same diff (or its history) matches that name as a pattern:

- Changed-line sets, and so Scope, Complexity, Readability, Reusability, Risk, Security, Maintainability (test ratio, coverage of added lines) and custom dimensions' line metrics: they now hold the named file's own lines only. Usually fewer lines are charged, and findings on lines the file didn't change no longer count as new; either direction is possible.
- Risk `bugfix` and `churn`: the named file's own commits only, so usually lower counts and a lower (less risky) Risk score.
- Fluff groups: hunks of the named file only.
- Gates follow the scores; a PR that was held only because of another file's lines or history may now pass. A file named `:x.py` that changed was read as `x.py`; when `x.py` didn't change it had no changed lines at all, so its findings now count where they were missed.

## Not covered here

- `outcomes._old_hunks` (SZZ labels) and `backtest._churn` pass paths the same way. Both files are being rewritten by open PRs (#55, #72, #73), so the fix belongs in those or a follow-up.
- With `GIT_ICASE_PATHSPECS=1` set, git still matches the literal name without regard to case. Forge doesn't set it; a machine that does gets case-insensitive matches, as before.
