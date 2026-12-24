# suite-mine: keep a case only on tests that ran

## Problem

`forge suite-mine` keeps a merged PR as an improvement case when its tests fail on the
tree before the PR and pass on the merged tree, the same way on each of `--runs` runs.
`suite_mine.check` collects each tree's results as a set and rejects a PR when a set holds
both outcomes (flaky), when "before" is `{True}` (already passes) or when "after" is
`{False}` (fails on the merged tree). With `--runs 0` or a negative value nothing runs,
both sets are empty, none of the three tests fires, and `check` returns "no objection".

So `forge suite-mine --runs 0` kept every PR that changes code and tests, ran no test,
wrote it into `suite.yaml` with the note "tests fail before, pass after", and exited 0.
Reproduced on `main` with `--test-command "false {tests}"` (a check that can never pass):
two cases written, one of them a refactor whose tests pass on both trees. `--limit 0`
or below wrote an empty suite and exited 0.

A suite is locked once merged and `forge agent qualify` grades agents against it, so an
unproven case is a bar that measures nothing (its tests may pass with no change at all)
or that no change can meet (its tests may fail on the merged tree too).

## Change

- `suite_mine.check` and `suite_mine.mine` raise `ValueError` when `runs` is below 1;
  `mine` does so before reading any history.
- `forge suite-mine` parses `--runs` and `--limit` with `_at_least_one`, an argparse type
  for whole numbers from 1 up. Anything else is a usage error naming the option and value,
  exit 2, before any test runs or any file is written. It mirrors the helper that open
  PR #247 adds to `commands/profile.py`; it stays local so the two PRs merge in any order.

## What can move

Only `forge suite-mine` output for `--runs` or `--limit` below 1: it now exits 2 and writes
no suite, where it used to write unproven or empty suites. No score, gate, scorecard,
fingerprint or posted output changes; valid values behave as before.

## Trade-offs

- `--limit` below 1 wasn't unsafe (it wrote an empty suite), but it is the same kind of
  input mistake on the same command, so it gets the same check.
- `--timeout` isn't checked here: a timeout of 0 makes every run time out, which rejects
  the PR, so it fails closed.
