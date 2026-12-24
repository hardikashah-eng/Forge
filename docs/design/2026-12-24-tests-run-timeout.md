# Refuse `forge tests run --timeout` below one second

## Problem

`forge tests run --timeout` is a plain integer with no lower bound. The sandbox passes it
to `subprocess.run`, which times a command out at once for 0 or a negative number. So
`--timeout 0` or `--timeout -1` ran nothing and still exited 0:

```text
forge: python base: did not run: setup failed (124): python -m venv --system-site-packages .forge-venv; ...
forge: python head: did not run: setup failed (124): python -m venv --system-site-packages .forge-venv; ...
```

The evidence file was written as usual and blamed the repository's setup for Forge's own
option. Handed to `forge score --test-evidence`, Compliance read it as "a required check
could not run" and blocked. That fails closed, but the cause shown is wrong, and the job
that ran the tests reported success.

#245 fixed the same problem in `forge mutate` and `forge coverage-map` and named this one
as not covered, because `forge tests run` lives in `cli.py`, which contributions don't
edit.

## Change

A new command module, `src/forge/commands/tests_timeout.py`. Command modules run before
`cli.py`'s own commands, so its `run` sees `forge tests run` first. It returns exit 2 with
one line when `--timeout` is below 1:

```text
forge: --timeout must be at least 1 second
```

and None otherwise, so a timeout of 1 or more reaches `forge tests run` unchanged. Nothing
runs and no evidence file is written. The check comes before the `--allow-exec` check and
before the repository is opened.

## Trade-offs and assumptions

- A module, not an edit to `cli.py` or an argparse `type=`: CONTRIBUTING.md keeps
  `cli.py` closed, and the `add_argument` line stays as it is. The cost is that the check
  sits in a different file from the option; the module's docstring says so.
- One second is the floor, as in #245. Any value of 1 or more is accepted, however short.
- Only a tightening: inputs that produced evidence before now exit 2; nothing that exited
  non-zero before now runs.
- `testrun.collect` and `Sandbox` are untouched, so library callers that pass a timeout
  of 0 directly still get the old behaviour. No caller in the repository does.

## What can change

Only `forge tests run` with `--timeout` below 1: exit 2 and one line instead of exit 0
and an evidence file that says setup failed. Scores, gates and fingerprints are
unchanged for every timeout of 1 or more. A gate workflow that passed such a timeout
blocked before (Compliance: a required check could not run) and now fails at the test
job instead.

## Not covered

`forge suite-mine --timeout` takes the same unbounded integer; an open PR edits that
command, so it is left for a follow-up.
