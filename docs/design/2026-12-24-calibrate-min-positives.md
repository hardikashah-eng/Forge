# `forge calibrate --min-positives` below 1

## Problem

`forge calibrate` refuses to fit when the fit split has fewer positive PRs than
`--min-positives` (default 30). The option took any integer, so `--min-positives 0` (or a
negative) let the fit run on a split with **no** positives. The logistic fit then has
nothing to learn from, every proposed weight comes out 0, and the command still reported
`fitted` with a report of `n/a` rows and no reason, which reads like a real proposal.

## Change

- `--min-positives` is parsed by a small argparse type in `commands/calibrate.py`: a whole
  number of at least 1. Anything else is a usage error (exit 2) naming the option, before
  any file is read or written.
- `calibrate.run` never asks for fewer than 1 positive in the fit split, whatever it is
  passed, so a library caller can't get a "fitted" result on no positives either. The
  refusal message names the minimum it used (`need 1 and 5`).

## What could move

Only `forge calibrate` and `calibrate.run` with a minimum below 1. The default (30), every
value of 1 or more, `forge proof-report` (which uses the default), scores and gates are
unchanged.

## Trade-offs

- `--min-positives 1` still fits on a single positive; that is the caller's explicit
  choice and stays allowed.
- The test split's minimum (`max(5, min_positives // 4)`) is unchanged.
