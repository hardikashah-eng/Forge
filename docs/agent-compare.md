# Comparing agents

`forge agent compare A B C --registry DIR` (and the MCP tool `compare_agents`) puts agents side
by side on their latest qualification and track record. When at least two of them have a
readable qualification report in the registry, it adds a **Composite, frontier and ranks**
section, read from the sealed reports in `reports/`:

| Column | What it is |
|---|---|
| Pass rate | Share of the suite's cases the agent passed |
| Quality | Mean quality of the passed cases, 0 to 1 (below) |
| Composite | Pass rate × quality |
| 95% interval | Percentile bootstrap of the composite over cases |
| Rank | 1 + the number of agents whose interval lies wholly above this agent's |
| Cost per case | Mean priced cost per case; "not priced" if any case had no price |
| Frontier | No other priced agent is both cheaper and has a higher composite |

Then, per task type (the case's set: regression, improvement, no-op), the **cheapest agent that
passes**: among priced agents that passed every case of that type, the one with the lowest mean
cost per case.

## Quality

A passed case's quality is the mean of its scorecard dimensions, each read by the direction in
its locked spec: a `higher_is_better` score counts as `score / 100`, a `lower_is_better` one
(Risk, Breaks, Complexity, Security) as `1 - score / 100`. Dimensions without a score, and
custom dimensions Forge has no locked spec for, are skipped. A passed case with no scorecard,
such as a no-op request answered with no change, counts as 1. Failed cases add nothing to
quality; they already lower the pass rate.

## Intervals and ranks

The bootstrap resamples cases 2,000 times. When every agent ran the same cases it is **paired**:
each round draws one set of case ids and scores every agent on it, so the difference between
agents isn't drowned by which cases happened to be drawn. Otherwise each agent is resampled on
its own cases, and the table says so.

The generator is seeded from the case ids, so the same reports always give the same table.
Ranks don't break ties by point estimates: two agents whose intervals overlap share a rank,
which keeps a small suite from crowning a winner it can't tell apart.

## What it never does

The comparison only reads reports. It never enters a scorecard, a gate or a fingerprint. A
report whose contents don't match its fingerprint is left out and named ("report fails its
check"), as is an agent with no qualification.
