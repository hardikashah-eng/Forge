# `forge replay --shard`: refuse shards that can't exist

## Problem

`forge replay --shard I/N` keeps the plan's picks whose index `idx` has `idx % N == I`.
The option was a plain string, split in `commands/replay.py` only after the clone and the
plan (which runs SZZ unless `--no-szz`) were done:

- `--shard 3/3` (or any I >= N) keeps no picks: the replay scored 0 PRs, wrote an empty
  `backtest.jsonl` and exited 0. A CI matrix numbered from 1 (`1/3`, `2/3`, `3/3`) therefore
  never scores shard 0, a third of the plan, and nothing fails. `forge proof-report` then
  pools the rest, and the verdicts that `forge propose-demotions` reads come from a subset.
  `forge proof-coverage` shows the gap only if someone reads it.
- `--shard 1/0` crashed with `ZeroDivisionError` after the plan was built.
- `--shard 0`, `0/1/2` or `a/b` crashed with a `ValueError` traceback after the plan.

## Change

`--shard` is parsed by `parse_shard` (argparse `type=`): `I/N` with integers, `N >= 1` and
`0 <= I < N`. Anything else is an argparse error (exit 2, `--shard` named in the message)
before any clone, plan or output directory. The help text and `docs/proof-replay.md` say
shards count from 0. `forge.replay.run` is unchanged.

## What can move

Only `forge replay` invocations with a shard that can't exist: they now exit 2 instead of
scoring nothing (exit 0) or crashing after the plan. Valid shards (`0/1` default, `0/3` to
`2/3` as `proof.yml` uses) give the same rows. No score, gate, fingerprint, spec or
scorecard changes.

## Trade-offs

- 1-based shards are refused, not translated: guessing the numbering would silently
  double-score or skip a shard in a mixed matrix.
- Validation lives in the CLI module only; `replay.run` (library) still trusts its caller,
  so as not to touch a file that open PRs edit.
