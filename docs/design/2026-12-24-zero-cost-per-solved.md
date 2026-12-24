# A run priced at $0 reports $0 per solved case

## Problem

`qualify.summarize` set `cost_per_solved_case_usd` only `if total_cost and solved`.
A run that was fully priced and cost exactly $0.00 (every model in the price table at
0, such as a local model, and no runner cost) has `total_cost == 0.0`, which is falsy,
so the cost per solved case came out `None`. `report.md` then dropped
"$0.0000 per solved case" even though the price was known, and `report.json`, the
registry entry and `forge agents compare` showed it as unknown.

## Change

The cost per solved case is now set when the total is known (not `None`), at least
one case was solved, and either the total is above zero or every case was fully
priced (`cost_note == "priced"`).

The last condition keeps one existing case the same: when no model in the run has a
price, `meter.effort` adds nothing and records `cost_usd = 0.0` with a
`partial: no price for …` note. That zero is not a real price, so the cost per solved
case stays `None` there, as before.

## What can move

- `report.json` / `report.md` of a qualification run that is fully priced at $0 with
  at least one solved case: `cost_per_solved_case_usd` becomes `0.0`, and the effort
  line gains ", $0.0000 per solved case".
- Registry entries onboarded from such reports carry `0.0` instead of `null`, so
  `forge agents compare` shows `$0.0000`, and `registry._peer_cost` counts that agent
  in the onboarded median. That can lower the median and so tighten the
  `max_cost_ratio` gate for other agents; a median of exactly 0 skips that gate, as
  the existing `if peers` check already did.
- No scorecard dimension, PR gate or other run changes. Paid runs and unpriced runs
  give the same numbers as before.

## Trade-offs

- A partially priced run whose priced part costs above zero still reports a cost per
  solved case (an undercount, with the partial note). That is unchanged here.
- Registry entries already written keep their `null`; they aren't rewritten.
