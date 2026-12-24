# Cache tokens with no cache price make the cost partial

December 24, 2026. A bug fix in `forge.meter`; no locked spec changes.

## Problem

`Price.cache_read` and `Price.cache_write` defaulted to `0.0`. A pricing table that lists a
model's `input` and `output` but leaves the cache prices out (an easy omission: most price
pages list them in a separate column) priced every cache read and write at zero, and the
effort record said `priced`. Agent runs are mostly cache reads, so the cost could be a
fraction of the real one, and `cost per solved case` would favour whichever agent caches
most. `pricing/README.md` already promises that missing prices are reported as `partial`,
never priced at zero; that held for models but not for their cache prices.

Example on `main`: `input: 3, output: 15`, a run with 0.1M input, 0.05M output, 2M cache
reads and 0.4M cache writes reports `cost_usd: 1.05`, note `priced`.

## Change

- `Price.cache_read` and `Price.cache_write` are now optional and default to unknown
  (`None`), not zero.
- `meter.effort` prices each model's tokens kind by kind (`_model_cost`). Cache tokens of a
  kind with no price are left out of the cost and named in the note, in the same
  `partial: no price for …` list as unpriced models: `partial: no price for claude-x cache
  reads`.
- A missing cache price changes nothing when the run used no tokens of that kind.
- `0` is still a price: a table can say a cache is free by writing it.

The example above now reports `cost_usd: 1.05`, note `partial: no price for claude-x cache
reads, claude-x cache writes`.

## What can move

- `Effort.cost_note` (and the qualification report's cost line built from it) turns from
  `priced` to `partial: …` for runs priced with a table that leaves cache prices out and
  used cache tokens. `cost_usd` itself doesn't change for those runs: the unpriced tokens
  were counted at zero before and are left out now.
- No score, dimension or gate reads cost, so no scorecard verdict changes.

## Trade-offs

- A table that left the cache prices out on purpose to mean "free" now reads as partial.
  Writing `0.0` restores `priced`; the README example already writes them out.
- The cost stays a lower bound rather than becoming `None`: the same choice Forge makes for
  a model with no price, so a partly priced run still has a number to compare.
