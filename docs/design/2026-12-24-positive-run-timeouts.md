# Refuse run timeouts below one second in `forge mutate` and `forge coverage-map`

## Problem

`forge mutate --timeout`, `--mutant-timeout` and `forge coverage-map --timeout` were plain
integers with no lower bound. The sandbox hands the value to `subprocess.run`, which
times out at once for 0 or a negative number.

- `forge mutate --mutant-timeout -1`: the unmutated run uses `--timeout` and passes, then
  every mutant run times out at once. A timed-out mutant counts as caught, so a PR whose
  tests catch 3 of 5 mutants was reported as "100% of mutants caught (5 of 5; 5 timed
  out)", exit 0. The per-mutant timeout is left out of the evidence fingerprint, so
  `forge score --mutation-evidence` accepted the file and showed 100% on the scorecard.
- `forge mutate --mutant-timeout 0` silently fell back to the default (`0 or ...`).
- `--timeout` of 0 or below in either command timed setup out and reported
  `n/a: setup failed (124)`, blaming the repository's setup.

## Change

`run()` in `commands/mutation.py` refuses `--timeout` or `--mutant-timeout` below 1 with
exit 2 and one line, next to the existing check on the budget flags.
`commands/coverage_map.py` refuses `--timeout` below 1 the same way. Nothing runs and no
file is written. The core modules (`mutation.py`, `covmap.py`, `testrun.py`) are
untouched; the MCP tools never pass a timeout.

## Trade-offs

- A check in `run()`, not an argparse `type=`: it matches the existing budget check, keeps
  the `add_argument` lines that open PRs touch as they are, and adds no public function.
- One second is the floor. Any value of 1 or more is accepted as before, however short.
- Only a tightening: inputs that produced a result before now exit 2; nothing that exited
  2 before now runs.

## Not covered

`forge tests run --timeout` (in `cli.py`, which contributions don't edit) and
`forge suite-mine --timeout` take the same unbounded integer.
