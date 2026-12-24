# Qualification report: say when the cost is partial

Status: **bug fix**. December 24, 2026.

## Problem

`meter.effort` prices each case from the pricing file. When the agent called a model the file has no price for, the case keeps the cost of what *was* priced and the note `partial: no price for <model>`. `qualify.summarize` sums those costs and joins the cases' notes with `"; "`, so the run's `EffortSummary.cost_note` carries the partial note (next to `priced` when other cases were fully priced).

`qualify.markdown` then wrote `(prices as of <date>)` whenever `pricing_as_of` was set, and showed `cost_note` only when it wasn't. A pricing file always sets `pricing_as_of`, so the partial note never reached `report.md` (or the MCP tool's `markdown` field). A reader saw, for example:

```text
cost $1.0000, $0.3333 per solved case (prices as of 2026-12-18)
```

for a run whose unpriced model calls aren't in that dollar figure.

## Fix

A private helper, `qualify._cost_basis`, builds the parenthesis after the cost:

- no pricing date: the note as before (`not priced: no pricing file`);
- a pricing date and every case priced: `prices as of <date>`, as before;
- a pricing date and some unpriced models: `partial: no price for <m1>, <m2>; prices as of <date>`. Models are merged across cases, de-duplicated and sorted; the `priced` part of a mixed note is dropped. Any other note text is kept, so nothing is hidden.

Only the Markdown changes. `report.json`, `EffortSummary` and `summarize` are untouched (open PR #222 edits `summarize`).

## Trade-offs

- The helper reads the notes by their text prefix (`partial: no price for `), the format `meter.effort` writes. A structured list of unpriced models would be sturdier but changes the sealed report's schema, so its fingerprint; left for a follow-up.
- Model names are split on `", "`, the separator `meter.effort` uses. A model id containing `", "` would be split; model ids don't contain spaces in practice.
- The dollar figure itself is unchanged: it is still the cost of what was priced. The note says it is partial instead of the report guessing the rest.
