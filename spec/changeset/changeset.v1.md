---
id: changeset
version: 1
title: Change-set aggregation
critical_repo_threshold: 0.8
critical_repo_bonus: 5
methods:
  min: lowest member score
  max: highest member score
  sum: sum of member scores, capped at 100
  weighted_mean: mean of member scores weighted by each member's changed lines
  union: v1 uses weighted_mean (exact union recalculation is planned for v2)
  max_plus_critical: highest member score + 5 per additional member whose highest criticality touched is ≥ 0.8, capped at 100
default_method: weighted_mean
---

# Change-set aggregation v1

**What it does:** scores PRs in different repos that make up one change (same ticket, agent session or feature) as a single unit. Risk can't hide by being split across repos or into small PRs, and the set merges together or not at all.

## Linking

A change set is declared in a manifest: a link ID (ticket, session or branch) and one entry per PR (`repo`, `base`, `head`, and optionally `repository` and `pr` to post the result). Every member is scored with the full scorecard on its own repo, using its own target branch's policy.

## Aggregation per dimension

Each dimension is aggregated on its own, using the `aggregate` method its locked spec declares. Nothing is averaged across dimensions.

| Method | Change-set value |
|---|---|
| `min` | lowest member score |
| `max` | highest member score |
| `sum` | sum of member scores, capped at 100 |
| `weighted_mean` | mean of member scores, weighted by each member's changed lines (added + removed) |
| `union` | v1: same as `weighted_mean`. v2 will recalculate from the pooled raw signals |
| `max_plus_critical` | highest member score, + 5 for each other member whose highest-criticality unit has `c ≥ 0.8`, capped at 100 |

Members where a dimension is `n/a` are left out of that dimension. If every member is `n/a`, so is the change set. Arithmetic is exact, and each aggregated value is rounded once, half up.

## Gate

For each dimension, the change-set gate is the worse of:

- the dimension's own gate thresholds, applied to the aggregated score; and
- the worst gate any member got for that dimension.

The change set's gate is the worst dimension gate. Every member PR is shown the **change-set** gate, so no member merges on its own while another member blocks: partial merges are blocked.

## Reproducibility

The change-set fingerprint covers each member's scorecard fingerprint, the link ID and this spec's hash.
