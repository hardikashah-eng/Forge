"""The proof replay: which merged PRs to score, resuming, and parallel workers.

``backtest.run`` scores the newest N PRs. Reverts are rare (about 1 PR in 300 in the
December 19 pilot), so a replay that finds enough of them must cover thousands of PRs. This
module makes that affordable and repeatable:

- **Case-control sample** (``controls_per_positive``): every uncensored PR labelled L1 or L2,
  plus a seeded random sample of the other code PRs, stratified by merge year. Each sampled
  PR carries ``weight`` = eligible PRs in its stratum ÷ sampled, so weighted metrics stand
  for the full history (see ``backtest.metrics``).
- **Resume**: rows are appended to ``backtest.jsonl`` as they are scored; a rerun with the
  same plan skips PRs already in the file. ``plan.json`` records the selection, and a rerun
  with a different plan is refused rather than mixed.
- **Parallel**: PRs are scored in ``jobs`` worker processes. Each PR is still scored
  ``runs`` times and any fingerprint mismatch stops the replay (PRs not started are
  cancelled; rows already scored are kept for the resume).
"""

from __future__ import annotations

import hashlib
import json
import random
import time
from collections.abc import Callable
from concurrent.futures import Future, ProcessPoolExecutor, as_completed
from pathlib import Path

from pydantic import BaseModel, PrivateAttr

from forge import backtest, outcomes, rowfile
from forge.backtest import Row
from forge.outcomes import Outcome
from forge.review_history import Review


class Pick(BaseModel):
    sha: str  # full
    parent: str
    weight: float


class Plan(BaseModel):
    repo: str
    head: str
    mode: str  # "newest" or "case-control"
    seed: int
    picks: list[Pick]
    _outcomes: dict[str, Outcome] = PrivateAttr(default_factory=dict)

    def digest(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()[:16]


class PlanMismatch(RuntimeError):
    pass


def _year(outcome: Outcome) -> int:
    return time.gmtime(outcome.merged_at).tm_year


def _eligible(repo: Path, ledger: list[Outcome],
              include_censored: bool) -> list[tuple[Outcome, str]]:  # fmt: skip
    found = []
    for o in ledger:
        if o.censored and not include_censored:
            continue
        parent = backtest._changes_code(repo, o)
        if parent:
            found.append((o, parent))
    return found


def case_control(eligible: list[tuple[Outcome, str]], per_positive: int,
                 seed: int) -> list[Pick]:  # fmt: skip
    """Every L1/L2 PR, plus ``per_positive`` clean PRs for each, sampled per merge year."""
    cases = [Pick(sha=o.sha, parent=p, weight=1.0) for o, p in eligible if o.positive]
    strata: dict[int, list[tuple[Outcome, str]]] = {}
    for o, p in eligible:
        if not o.positive:
            strata.setdefault(_year(o), []).append((o, p))
    quota = per_positive * len(cases)
    total = sum(len(v) for v in strata.values())
    rng = random.Random(seed)  # noqa: S311 - a recorded seed, for a reproducible sample
    controls = []
    for year in sorted(strata):
        pool = sorted(strata[year], key=lambda t: t[0].sha)
        take = min(len(pool), round(quota * len(pool) / total)) if total else 0
        for o, p in rng.sample(pool, take) if take else []:
            controls.append(Pick(sha=o.sha, parent=p, weight=round(len(pool) / take, 4)))
    return sorted(cases + controls, key=lambda k: k.sha)


def plan(repo: Path, name: str, head: str = "HEAD", count: int = 200,
         window_days: int = 180, include_censored: bool = False,
         per_positive: int | None = None, seed: int = 20261219,
         szz: bool = True, reviews: dict[str, Review] | None = None) -> Plan:  # fmt: skip
    """Which PRs to score: the newest ``count``, or a case-control sample."""
    ledger = outcomes.label(repo, head, window_days=window_days, szz=szz, reviews=reviews)
    eligible = _eligible(repo, ledger, include_censored)
    if per_positive is None:
        picks = [Pick(sha=o.sha, parent=p, weight=1.0) for o, p in reversed(eligible)][:count]
        result = Plan(repo=name, head=head, mode="newest", seed=0, picks=picks)
    else:
        result = Plan(repo=name, head=head, mode="case-control", seed=seed,
                      picks=case_control(eligible, per_positive, seed))  # fmt: skip
    result._outcomes = {o.sha: o for o in ledger}
    return result


def _load(path: Path) -> dict[str, Row]:
    if not path.is_file():
        return {}
    return {r.sha: r for r in rowfile.read(path).rows}


def _check_plan(out: Path, p: Plan) -> None:
    file = out / "plan.json"
    if file.is_file():
        recorded = json.loads(file.read_text())
        if recorded.get("digest") != p.digest():
            raise PlanMismatch(f"{out} holds a replay with another plan; use a new --out")
    out.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps({"digest": p.digest(), **p.model_dump()}, indent=1) + "\n")


def _score(repo: str, outcome: Outcome, pick: Pick, runs: int, only: list[str] | None,
           name: str) -> Row:  # fmt: skip
    return backtest.score_one(Path(repo), outcome, pick.parent, runs, only, pick.weight, name)


def run(repo: Path, p: Plan, out: Path, runs: int = 2, only: list[str] | None = None,
        jobs: int = 1, progress: Callable[[str], None] | None = None,
        shard: tuple[int, int] = (0, 1)) -> list[Row]:  # fmt: skip
    """Score every PR in the plan (or in shard ``i`` of ``n``: every n-th pick) not already
    in ``out/backtest.jsonl``, appending as it goes; returns the shard's rows in plan order."""
    _check_plan(out, p)
    path = out / "backtest.jsonl"
    if rowfile.mend(path) and progress:
        progress(f"{path}: dropped a partly written last line (an interrupted replay); "
                 "that PR is scored again")  # fmt: skip
    done = _load(path)
    mine = [k for idx, k in enumerate(p.picks) if idx % shard[1] == shard[0]]
    todo = [k for k in mine if k.sha[:12] not in done]
    args = [(str(repo), p._outcomes[k.sha], k, runs, only, p.repo) for k in todo]
    with path.open("a", encoding="utf-8") as fh:

        def keep(row: Row) -> None:
            done[row.sha] = row
            fh.write(json.dumps(row.model_dump(mode="json"), sort_keys=True) + "\n")
            fh.flush()
            if progress:
                progress(f"{row.sha} {row.gate} {'positive' if row.positive else ''}"
                         f" ({len(done)}/{len(mine)})")  # fmt: skip

        if jobs <= 1:
            for a in args:
                keep(_score(*a))
        else:
            _parallel(args, jobs, keep)
    return [done[k.sha[:12]] for k in mine if k.sha[:12] in done]


def _parallel(args: list[tuple[str, Outcome, Pick, int, list[str] | None, str]], jobs: int,
              keep: Callable[[Row], None]) -> None:  # fmt: skip
    """Score ``args`` in ``jobs`` processes, keeping each row as it finishes.

    The first error (a fingerprint mismatch, Ctrl-C) stops the replay as it does with one
    job: PRs not started yet are cancelled rather than all scored and thrown away, and rows
    that finished while the running ones wound down are still kept, so a rerun resumes.
    """
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        futures = [pool.submit(_score, *a) for a in args]
        seen: set[Future[Row]] = set()
        try:
            for future in as_completed(futures):
                seen.add(future)
                keep(future.result())
        except BaseException:
            pool.shutdown(wait=True, cancel_futures=True)
            for future in futures:
                if future not in seen and not future.cancelled() and not future.exception():
                    keep(future.result())
            raise
