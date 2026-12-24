# A mistyped repo path is an input error, not a traceback

Status: **built** (bug fix). December 24, 2026.

## Problem

`forge outcomes`, `forge backtest` and `forge replay` take one `repo` argument, documented as "a local clone (full history) or a git URL". All three resolve it with `commands.validate._checkout`: a directory is used in place; anything else went straight to `git clone` with `check=True`.

So a mistyped local path (`forge backtest ./flsak`) was handed to `git clone` as if it were a URL. git failed, and the user saw a `subprocess.CalledProcessError` traceback, exit 1, with git's own reason swallowed by `capture_output`. A URL that wouldn't clone (wrong name, no access) looked the same.

## Fix

`_checkout` now tells the two cases apart with git's own rule for what is a URL: `scheme://…`, or scp-like `[user@]host:path` with no slash before the first colon. Anything else is a local path.

- A local path that doesn't exist prints `forge: no such directory: <path> (give a local clone or a git URL)` and exits 2.
- A URL (or an existing non-directory, such as a bundle file) is cloned as before. If `git clone` fails, Forge prints `forge: could not clone <repo>: <git's first "fatal:" line>` and exits 2.

Exit 2 is what the other `forge` commands use for bad input. The helper prints and raises `SystemExit(2)` itself rather than returning a code, so `forge replay`, which calls it from its own module, gets the same clean error without being edited.

## What can change

Only the failure path of these three commands: stderr text and exit status (traceback and 1 become one line and 2). No score, gate, dimension, scorecard, fingerprint or output file changes. A valid directory or a URL that clones behaves exactly as before.

## Trade-offs and assumptions

- A helper that exits the process is only safe because its callers are CLI commands; the MCP `label_outcomes` tool takes a directory and doesn't call it. The docstring says so.
- git's own URL rule is copied, not asked of git. On Windows a drive path like `C:\x` that doesn't exist reads as scp-like and goes to `git clone`, which still fails cleanly with git's reason.
- Only the first `fatal:` line is shown; git's generic advice after it is dropped.

## Follow-ups

- A private HTTPS URL can still make `git clone` wait for a password on a terminal. Setting `GIT_TERMINAL_PROMPT=0` would fail fast instead; that is a behaviour choice left for its own change.
