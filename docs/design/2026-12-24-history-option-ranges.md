# Refuse history counts below 1 in scan-repo, propose-profile and detect-drift

## Problem

`forge scan-repo`, `forge propose-profile` and `forge detect-drift` read `--window-days`
and `--depth` (and `scan-repo` reads `--top`) as plain integers and pass them straight to
`profiling.scan` and `profiling.summary`. Values below 1 didn't fail; they produced wrong
output and exit 0:

- `--window-days -30`: the history window starts after the revision, so every file shows
  0 commits, 0 bug fixes and 0 commits in the last 90 days. `propose-profile` then
  proposes every area at 0.1, below the 0.2 default, with `window_days: -30` in the file.
- `--depth 0` or `--depth -1`: areas stop being directory levels. Top-level files and
  `lib/` files land under a `*` rule beside `src/**`, and unrelated directories share one
  rule.
- `--top -1`: the ranking is sliced `[:-1]`, so the table drops its last row instead of
  showing "no limit"; `--top 0` prints an empty table.

## Change

`commands/profile.py` parses the three options with `_at_least_one`, an argparse type
that accepts whole numbers from 1 up. Anything else is an argparse error: usage, one line
naming the option and the value, exit 2, before any git command runs or any file is
written. `detect-drift` gets the check for free because it registers the same
`history_options`.

Values of 1 and more behave exactly as before.

## Why here

`profiling.py` and the drift modules are being changed by other open PRs. The two
commands' argument parsing is the narrowest place that covers all three commands.

## Trade-offs and assumptions

- A depth of 0 is refused, though it could be read as "one area for the whole repo".
  On `main` it never meant that (`src/` files kept their own `src/**` rule), so nothing
  that worked is lost.
- The MCP tools `scan_repo` and `propose_profile` take the same numbers and aren't
  checked here; open PR #161 rewrites their bodies.

## What can change

Only these commands' handling of values below 1 (exit 2 instead of output and exit 0).
No score, gate, verdict, scorecard or policy reading changes.
