# `forge dimensions check` reports duplicate dimension ids

## Problem

Each file in `.forge/dimensions/` defines one custom dimension, and its `id` is meant to be unique (docs/dimensions.md, section 2). Nothing enforced that. With two active files sharing an id, `forge dimensions check` listed both and exited 0, and `forge score` then scored both under the one id:

- the scorecard held two rows with the same id;
- `Scorecard.dimension(id)` and everything keyed by id (`qualify` scores, `backtest` signals, per-id policy settings and demotion) saw only one of them, or applied one setting to both.

The gate itself still took the worst of the two rows, so no result was lost from the gate, but the scorecard and JSON were ambiguous.

## Change

`forge dimensions check` now prints one problem per id that more than one file defines, naming every file, and exits 1:

```text
forge: .forge/dimensions/a.yaml, .forge/dimensions/b.yaml: id 'privacy' is defined by 2 files
```

It counts every file that parses, whatever its `status`, because a `proposed` or `disabled` file collides as soon as it is switched on.

## Not changed

Scoring (`custom_dimensions.run_all`) is unchanged: open PRs edit those lines. Failing closed at scoring time, like a reused built-in id, is a follow-up once they merge.
