# Sandbox shim: a malformed command line always exits 125

Status: **built** (bug fix). December 23, 2026.

No locked spec changes. No score, dimension or gate rule changes. Only `forge.netshim`'s handling of its own options changes.

## Problem

`forge.netshim` is the first process inside the hardened sandbox's network namespace. Its docstring promises: exit status 125 means the shim refused or failed and the command never ran. `forge.netiso.shim_command` always builds `--check [--relay 3128=SOCKET] -- command…`, so Forge's own calls were fine, but the parser broke that promise for any other command line:

- `--relay` with no value (`--relay -- true`) raised `IndexError`: a traceback and exit 1, which reads as "the command failed", not "the shim refused".
- A port outside 0-65535 (`--relay 70000=SOCK`) passed `int()` and then `bind()` raised `OverflowError`, which the `except (OSError, ValueError)` around `start_relay` didn't catch: same traceback, exit 1.
- `--relay 3128` (no `=`) or `--relay 3128=` started a relay to an empty socket path; every setup connection was then dropped silently while the command ran.
- Unknown options and stray words were ignored. A misspelt `--chek` ran the command **without** the "only `lo` in this namespace" check: the isolation check failed open.
- A repeated `--check` or `--relay` was ignored silently (only the first `--relay` counted).

## Change

A private `_parse_options(options)` walks the options before `--` once and returns `(check, relay)`, raising `ValueError` for: an unknown or repeated option; `--relay` with no value; a port that isn't ASCII digits in 1-65535; no `=` or an empty socket path. `main` turns that into `_fail(...)`, so it's one `forge-netshim: …` line on stderr and exit 125 before loopback, relay or command. `OverflowError` is also added to the `start_relay` handler as a backstop. The socket path is everything after the first `=`, as before, so a path containing `=` still works.

## What can move

- Scores, gates, verdicts, evidence: nothing, for command lines Forge builds itself (`--check` and `--check --relay 3128=SOCKET`, unchanged; a test runs `netiso.shim_command`'s output through the shim).
- A hand-written or future malformed shim command line now exits 125 ("shim failed", which `testrun` already treats as the sandbox refusing) instead of a traceback with exit 1, or instead of running without the check or with a dead relay.

## Trade-offs and assumptions

- Port 0 is refused: the relay's port has to be known to the proxy settings inside the namespace, and 0 asks the kernel for a random one.
- Repeated options are refused rather than "last wins", since nothing builds them and a silent pick hides a caller bug.
- Stays standard-library only and keeps `python -I -S` compatibility (no `argparse` dependency change; `argparse` would also print usage and exit 2, not 125).

## Tests

`tests/test_netshim_argv.py`: 12 malformed command lines each exit 125, start no relay and run nothing, with one stderr line; an out-of-range port with the real `start_relay` exits 125; netiso's own command line and the no-option / `--check` forms still run. On `main`, 11 of the 15 tests fail (`--relay --check` and a non-ASCII-digit port already reached `_fail` through `ValueError`).
