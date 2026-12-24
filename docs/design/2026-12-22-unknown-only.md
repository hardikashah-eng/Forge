# `--only` with a dimension that doesn't exist fails closed

Status: **built**. December 22, 2026. No locked spec changes.

## The bug

`forge score --only complexty` (a typo for `complexity`) scored no dimension at all. With nothing scored, the gate is the worst of nothing, which is PASS: the command printed an empty scorecard and exited 0, whatever the PR did. The MCP tool `score_pr` with `only=["complexty"]` did the same. `forge explain` already refuses an unknown dimension (exit 2); `forge score` didn't check.

A CI job pinned to a misspelled `--only` therefore passed every PR without measuring anything, and nothing on the scorecard said so.

## The fix

`scorecard.score_in` compares `only` with the dimensions that exist: the built-ins, plus the custom dimension files in the policy revision's `.forge/dimensions/`. Each id that is neither is refused with one extra result:

- id `unknown_dimensions`, title *Unknown dimensions*, score n/a;
- gate: the policy's `gate.on_check_error` (BLOCK by default), the same level as an unreadable custom dimension file;
- a reason naming the unknown ids and the ids Forge has, and one `incomplete` line per unknown id.

Known ids in the same list still score as before. A dimension the policy turns off (`enabled: false`) is known, so asking for it still scores nothing and passes: that is the policy's decision, not a typo.

## What can move

- `forge score --only …`, MCP `score_pr(only=…)`, and `forge backtest` / `forge replay` with `--only`: only when the list names an id that isn't a dimension. Those runs now carry an *Unknown dimensions* row and gate at `on_check_error` (exit 1 with the default `--fail-on block`) instead of PASS.
- Scores of real dimensions, every run without `--only`, and every run whose `--only` names only real dimensions: unchanged, fingerprints included.

## Trade-offs

- **Gate, not exit 2.** A refused result reaches every caller (CLI, MCP, backtests) through one function and shows on the scorecard and PR comment. Exit 2 would read more like a usage error, but custom dimension ids are only known once the policy revision is open, so the check has to live in the scorer.
- **Backtests.** A custom dimension that a historical parent commit didn't have yet is unknown at that commit, so a backtest with `--only <custom id>` gates those rows at `on_check_error`. Before, they silently scored nothing and passed.
