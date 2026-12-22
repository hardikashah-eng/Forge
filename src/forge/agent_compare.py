"""Comparing qualified agents: composite score, quality-versus-cost frontier, intervals, ranks.

Everything here is read from sealed qualification reports and is deterministic: the bootstrap
draws from a generator seeded by the case ids, so the same reports always give the same table.
None of it enters a scorecard or a fingerprint; it only reports on agents.

- **Quality** of a passed case is the mean of its scorecard dimensions, each turned into a
  0..1 "goodness" by its locked direction (``lower_is_better`` dimensions count as
  ``1 - score/100``). A passed case with no scorecard (a no-op answered with no change) counts
  as 1. Failed cases add nothing to quality; they lower the pass rate.
- **Composite** = pass rate x mean quality of the passed cases.
- **Cost** is the mean priced cost per case; an agent with any unpriced case has no cost and
  stays off the frontier.
- **Frontier**: priced agents no other priced agent beats on both composite and cost.
- **Intervals**: percentile bootstrap 95% over cases (paired when every agent ran the same
  cases). **Rank** = 1 + the number of agents whose interval lies wholly above this one's,
  so agents whose intervals overlap share a rank.
- **Cheapest that passes**, per task type (the case's set): among agents that passed every
  case of that type, the lowest mean cost per case.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from forge import registry
from forge import spec as spec_mod
from forge.dimensions import registry as dimension_registry
from forge.qualify import CaseResult, Report, load_report

ROUNDS = 2000
LEVEL = 0.95


@cache
def directions() -> dict[str, str]:
    """Each built-in dimension's direction, from its locked spec."""
    out: dict[str, str] = {}
    for d in dimension_registry():
        loaded = spec_mod.load(d.spec_file, d.spec_sha256)
        out[d.id] = str(loaded.params.get("direction", "higher_is_better"))
    return out


def case_quality(case: CaseResult, dirs: dict[str, str]) -> float:
    """A passed case's quality in 0..1; dimensions with no score or no known spec are skipped."""
    parts = []
    for dim, score in sorted(case.scores.items()):
        if score is None or dim not in dirs:
            continue
        s = min(max(score, 0), 100) / 100
        parts.append(s if dirs[dim] == "higher_is_better" else 1 - s)
    return sum(parts) / len(parts) if parts else 1.0


def composite(cases: list[CaseResult], dirs: dict[str, str]) -> tuple[float, float, float]:
    """(pass rate, mean quality of passed cases, composite) for these cases."""
    if not cases:
        return 0.0, 0.0, 0.0
    passed = [c for c in cases if c.passed]
    rate = len(passed) / len(cases)
    quality = sum(case_quality(c, dirs) for c in passed) / len(passed) if passed else 0.0
    return rate, quality, rate * quality


def mean_cost(cases: list[CaseResult]) -> float | None:
    """Mean cost per case in USD, or None if any case is unpriced."""
    costs = [c.effort.cost_usd for c in cases]
    if not costs or any(x is None for x in costs):
        return None
    return sum(x for x in costs if x is not None) / len(costs)


@dataclass
class AgentResult:
    name: str
    cases: int
    pass_rate: float
    quality: float
    composite: float
    cost_per_case: float | None
    low: float = 0.0
    high: float = 0.0
    rank: int = 1
    frontier: bool = False


@dataclass
class Comparison:
    agents: list[AgentResult]
    paired: bool
    cheapest: dict[str, str | None] = field(default_factory=dict)  # task type -> agent
    rounds: int = ROUNDS


def _seed(reports: dict[str, Report]) -> int:
    ids = sorted(f"{n}:{c.id}" for n, r in reports.items() for c in r.cases)
    return int.from_bytes(hashlib.sha256("\n".join(ids).encode()).digest()[:8], "big")


def _interval(values: list[float]) -> tuple[float, float]:
    ordered = sorted(values)
    tail = (1 - LEVEL) / 2
    lo = ordered[int(round(tail * (len(ordered) - 1)))]
    hi = ordered[int(round((1 - tail) * (len(ordered) - 1)))]
    return lo, hi


def bootstrap(reports: dict[str, Report], dirs: dict[str, str], rounds: int = ROUNDS,
              ) -> tuple[dict[str, tuple[float, float]], bool]:  # fmt: skip
    """95% composite intervals per agent, and whether the resampling was paired."""
    rng = random.Random(_seed(reports))  # noqa: S311 - seeded by case ids, reproducible
    by_id = {n: {c.id: c for c in r.cases} for n, r in reports.items()}
    id_sets = {frozenset(ids) for ids in by_id.values()}
    paired = len(id_sets) == 1 and len(reports) > 1
    draws: dict[str, list[float]] = {n: [] for n in reports}
    if paired:
        ids = sorted(next(iter(id_sets)))
        for _ in range(rounds):
            picked = [ids[rng.randrange(len(ids))] for _ in ids] if ids else []
            for n in sorted(reports):
                draws[n].append(composite([by_id[n][i] for i in picked], dirs)[2])
    else:
        for n in sorted(reports):
            cases = reports[n].cases
            for _ in range(rounds):
                sample = [cases[rng.randrange(len(cases))] for _ in cases] if cases else []
                draws[n].append(composite(sample, dirs)[2])
    return {n: _interval(v) for n, v in draws.items()}, paired


def frontier(agents: list[AgentResult]) -> set[str]:
    """Priced agents that no other priced agent beats on composite and cost at once."""
    priced = [a for a in agents if a.cost_per_case is not None]
    on: set[str] = set()
    for a in priced:
        beaten = any(
            b is not a
            and (b.cost_per_case or 0) <= (a.cost_per_case or 0)
            and b.composite >= a.composite
            and ((b.cost_per_case or 0) < (a.cost_per_case or 0) or b.composite > a.composite)
            for b in priced
        )
        if not beaten:
            on.add(a.name)
    return on


def cheapest_by_type(reports: dict[str, Report]) -> dict[str, str | None]:
    """Per task type: the priced agent with the lowest cost per case among those that passed
    every case of that type (None if no priced agent did)."""
    types = sorted({c.set for r in reports.values() for c in r.cases})
    out: dict[str, str | None] = {}
    for t in types:
        best: tuple[float, str] | None = None
        for n in sorted(reports):
            cases = [c for c in reports[n].cases if c.set == t]
            cost = mean_cost(cases)
            if cases and all(c.passed for c in cases) and cost is not None:
                best = min(best, (cost, n)) if best else (cost, n)
        out[t] = best[1] if best else None
    return out


def compare(reports: dict[str, Report], rounds: int = ROUNDS) -> Comparison:
    """Compare agents by their qualification reports (name -> report)."""
    dirs = directions()
    agents = []
    for n in sorted(reports):
        rate, quality, comp = composite(reports[n].cases, dirs)
        agents.append(AgentResult(n, len(reports[n].cases), rate, quality, comp,
                                  mean_cost(reports[n].cases)))  # fmt: skip
    intervals, paired = bootstrap(reports, dirs, rounds)
    for a in agents:
        a.low, a.high = intervals[a.name]
    for a in agents:
        a.rank = 1 + sum(1 for b in agents if b.low > a.high)
    on = frontier(agents)
    for a in agents:
        a.frontier = a.name in on
    agents.sort(key=lambda a: (a.rank, -a.composite, a.name))
    return Comparison(agents, paired, cheapest_by_type(reports), rounds)


def markdown(result: Comparison) -> str:
    """The comparison as a Markdown section."""
    lines = [
        "### Composite, frontier and ranks",
        "",
        "| Rank | Agent | Pass rate | Quality | Composite | 95% interval | Cost per case "
        "| Frontier |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for a in result.agents:
        cost = f"${a.cost_per_case:,.4f}" if a.cost_per_case is not None else "not priced"
        lines.append(
            f"| {a.rank} | {a.name} | {a.pass_rate:.0%} | {a.quality:.2f} | {a.composite:.2f} "
            f"| {a.low:.2f} to {a.high:.2f} | {cost} | {'yes' if a.frontier else ''} |"
        )
    how = "paired over the same cases" if result.paired else "each agent over its own cases"
    lines += [
        "",
        f"Composite = pass rate x mean quality of passed cases. Intervals: bootstrap, "
        f"{result.rounds:,} rounds, {how}, seeded by the case ids. Agents share a rank "
        "unless one's interval lies wholly above the other's. Frontier: no priced agent is "
        "both cheaper and better.",
    ]
    if result.cheapest:
        lines += ["", "| Task type | Cheapest agent that passes every case |", "|---|---|"]
        for t, name in result.cheapest.items():
            lines.append(f"| {t} | {name or 'none (no priced agent passed them all)'} |")
    return "\n".join(lines)


def registry_section(root: Path, names: list[str]) -> str:
    """The comparison section for ``forge agent compare``, read from each agent's latest
    qualification report in the registry. Agents without a readable, untampered report are
    named and left out; with fewer than two left there is nothing to compare."""
    reports: dict[str, Report] = {}
    skipped: list[str] = []
    for name in names:
        status = registry.status(root, name)
        q = status.qualification if status else None
        if q is None:
            skipped.append(f"{name} (no qualification)")
            continue
        try:
            reports[name] = load_report(root / q.report)
        except (OSError, ValueError) as err:
            reason = "report missing" if isinstance(err, OSError) else "report fails its check"
            skipped.append(f"{name} ({reason})")
    if len(reports) < 2:
        return ""
    text = "\n\n" + markdown(compare(reports))
    if skipped:
        text += "\n\nLeft out: " + ", ".join(skipped) + "."
    return text
