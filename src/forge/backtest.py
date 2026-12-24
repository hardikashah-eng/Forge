"""Backtest: would Forge have flagged the merged PRs that later turned out bad?

Each merged PR is scored exactly as the gate would have scored it (parent → merge commit),
then compared with its outcome from the ledger (:mod:`forge.outcomes`). The report answers
the questions in docs/validation-plan.md §5: catch rate, review load, precision, PRs
reviewed per catch, lift over "flag the largest PRs" and over "flag the most-churned files"
at the same review load, AUC per dimension, and the defect rate by Risk decile.

"Caught" means flagged for a person before merge (REVIEW or BLOCK), not prevented.
Every PR is scored ``runs`` times; any fingerprint mismatch stops the run.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

from pydantic import BaseModel, Field

from forge import gitpaths, outcomes, scorecard
from forge.outcomes import CODE_SUFFIXES, DAY, Outcome


class Row(BaseModel):
    sha: str
    pr: str
    title: str
    lines_changed: int
    files_changed: int
    churn: int  # commits touching the changed files in the 90 days before the base
    gate: str
    fingerprint: str
    risk_by_dimension: dict[str, int] = Field(default_factory=dict)  # higher = riskier
    # per dimension, per signal: {"raw", "good", "bad"} as scored (for calibration)
    signals: dict[str, dict[str, dict[str, float | None]]] = Field(default_factory=dict)
    merged_at: int = 0
    # case-control replay: clean PRs in this PR's stratum ÷ sampled (1 for full replays)
    weight: float = 1.0
    repo: str = ""
    positive: bool
    positive_any: bool
    positive_review: bool = False  # R1, sent back in review; never in the headline
    labels: list[str] = Field(default_factory=list)


class Metrics(BaseModel):
    prs: int  # PRs replayed
    population: float = 0.0  # PRs they stand for (sum of weights); = prs for full replays
    positives: int
    flagged: int
    caught: int
    catch_rate: float | None
    review_load: float
    precision: float | None
    reviewed_per_catch: float | None
    size_catch_rate: float | None  # flag the k largest PRs, k = flagged
    churn_catch_rate: float | None  # flag the k PRs touching the most-churned files
    lift_over_size: float | None
    lift_over_churn: float | None
    auc: dict[str, float | None]
    risk_deciles: list[tuple[int, int, int]]  # (decile, PRs, positives)


class ReproducibilityError(RuntimeError):
    pass


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout


def _size(repo: Path, base: str, head: str) -> tuple[int, int, list[str]]:
    """(files, lines, paths) changed; ``paths`` names each file as on disk, a renamed file
    under its new and its old path (the old one is what has history before the base)."""
    from forge import numstat  # imported here to keep this fix out of the shared import block

    changes = numstat.parse(_git(repo, *numstat.diff_args(base, head, renames=True)))
    paths = [p for c in changes for p in (c.path, c.old_path) if p is not None]
    return len(changes), sum(c.lines for c in changes), paths


def _churn(repo: Path, base: str, paths: list[str]) -> int:
    if not paths:
        return 0
    when = int(_git(repo, "log", "-1", "--format=%ct", base).strip())
    log = _git(repo, "log", "--first-parent", f"--since={when - 90 * DAY}", "--format=%H",
               base, "--", *paths[:200])  # fmt: skip
    return len(log.split())


def auc(scores: Sequence[float], labels: Sequence[bool],
        weights: Sequence[float] | None = None) -> float | None:  # fmt: skip
    """Probability that a random positive scores riskier than a random negative (ties ½),
    each PR counted by its weight."""
    w = list(weights) if weights is not None else [1.0] * len(scores)
    total_pos = sum(wi for wi, y in zip(w, labels, strict=True) if y)
    total_neg = sum(wi for wi, y in zip(w, labels, strict=True) if not y)
    if not total_pos or not total_neg:
        return None
    wins = below = 0.0
    ordered = sorted(zip(scores, labels, w, strict=True), key=lambda t: t[0])
    i = 0
    while i < len(ordered):
        j = i
        pos = neg = 0.0
        while j < len(ordered) and ordered[j][0] == ordered[i][0]:
            pos += ordered[j][2] if ordered[j][1] else 0.0
            neg += 0.0 if ordered[j][1] else ordered[j][2]
            j += 1
        wins += pos * (below + 0.5 * neg)
        below += neg
        i = j
    return round(wins / (total_pos * total_neg), 4)


def _top_k_catch(rows: list[Row], key: Callable[[Row], int], k: float,
                 bad: Callable[[Row], bool]) -> float | None:  # fmt: skip
    """Share of positives (by weight) among the riskiest rows by ``key``, taken until their
    weight reaches ``k``."""
    positives = sum(r.weight for r in rows if bad(r))
    if not positives:
        return None
    taken = caught = 0.0
    for r in sorted(rows, key=lambda r: (-key(r), r.sha)):
        if taken >= k - 1e-9:
            break
        taken += r.weight
        caught += r.weight if bad(r) else 0.0
    return round(caught / positives, 4)


def _diff(a: float | None, b: float | None) -> float | None:
    return round(a - b, 4) if a is not None and b is not None else None


def _deciles(rows: list[Row], bad: Callable[[Row], bool]) -> list[tuple[int, int, int]]:
    """Rows ordered by Risk, cut into ten parts of equal weight: (decile, PRs, positives),
    with PRs and positives counted by weight and rounded."""
    ranked = sorted((r for r in rows if "risk" in r.risk_by_dimension),
                    key=lambda r: (r.risk_by_dimension["risk"], r.sha))  # fmt: skip
    total = sum(r.weight for r in ranked)
    parts: dict[int, list[float]] = {}
    seen = 0.0
    for r in ranked:
        d = min(9, int(10 * (seen + r.weight / 2) / total)) if total else 0
        cell = parts.setdefault(d + 1, [0.0, 0.0])
        cell[0] += r.weight
        cell[1] += r.weight if bad(r) else 0.0
        seen += r.weight
    return [(d, round(n), round(p)) for d, (n, p) in sorted(parts.items())]


def _share(part: float, whole: float) -> float | None:
    return round(part / whole, 4) if whole else None


def metrics(rows: list[Row], any_label: bool = False) -> Metrics:
    """Headline metrics use L1 + L2; ``any_label`` also counts L3, L4 and FF as positive.
    Rates are weighted, so a case-control replay reports what the full history would show."""

    def bad(r: Row) -> bool:
        return r.positive_any if any_label else r.positive

    population = sum(r.weight for r in rows)
    flagged = [r for r in rows if r.gate in ("review", "block")]
    flagged_w = sum(r.weight for r in flagged)
    caught_w = sum(r.weight for r in flagged if bad(r))
    positives_w = sum(r.weight for r in rows if bad(r))
    catch = _share(caught_w, positives_w)
    size = _top_k_catch(rows, lambda r: r.lines_changed, flagged_w, bad)
    churn = _top_k_catch(rows, lambda r: r.churn, flagged_w, bad)
    labels = [bad(r) for r in rows]
    weights = [r.weight for r in rows]
    aucs: dict[str, float | None] = {
        "size (lines changed)": auc([r.lines_changed for r in rows], labels, weights),
        "churn": auc([r.churn for r in rows], labels, weights),
    }
    for dim in sorted({d for r in rows for d in r.risk_by_dimension}):
        scored = [r for r in rows if dim in r.risk_by_dimension]
        aucs[dim] = auc([r.risk_by_dimension[dim] for r in scored], [bad(r) for r in scored],
                        [r.weight for r in scored])  # fmt: skip
    return Metrics(
        prs=len(rows), population=round(population, 1), positives=sum(labels),
        flagged=len(flagged), caught=sum(bad(r) for r in flagged), catch_rate=catch,
        review_load=_share(flagged_w, population) or 0.0,
        precision=_share(caught_w, flagged_w),
        reviewed_per_catch=round(flagged_w / caught_w, 2) if caught_w else None,
        size_catch_rate=size, churn_catch_rate=churn,
        lift_over_size=_diff(catch, size), lift_over_churn=_diff(catch, churn),
        auc=aucs, risk_deciles=_deciles(rows, bad),
    )  # fmt: skip


def _changes_code(repo: Path, outcome: Outcome) -> str | None:
    """The PR's parent, if it has one and changes code."""
    parents = _git(repo, "log", "-1", "--format=%P", outcome.sha).split()
    if not parents:
        return None
    changed = gitpaths.split_paths(_git(repo, "diff", "-z", "--name-only", parents[0], outcome.sha))
    return parents[0] if any(p.endswith(CODE_SUFFIXES) for p in changed) else None


def score_one(repo: Path, outcome: Outcome, parent: str, runs: int = 2,
              only: list[str] | None = None, weight: float = 1.0,
              name: str = "") -> Row:  # fmt: skip
    """Score one merged PR as the gate would have, ``runs`` times (fingerprints must match)."""
    cards = [scorecard.score(repo, parent, outcome.sha, only=only, use_merge_base=False)
             for _ in range(max(runs, 1))]  # fmt: skip
    prints = {c.fingerprint for c in cards}
    if len(prints) > 1:
        raise ReproducibilityError(f"{outcome.sha[:12]}: {len(prints)} different fingerprints")
    card = cards[0]
    files, lines, paths = _size(repo, parent, outcome.sha)
    risk = {
        d.id: (d.score if d.direction == "lower_is_better" else 100 - d.score)
        for d in card.dimensions if d.score is not None
    }  # fmt: skip
    signals = {d.id: {s.id: {"raw": s.raw, "good": s.good, "bad": s.bad}
                      for s in d.signals} for d in card.dimensions}  # fmt: skip
    return Row(
        sha=outcome.sha[:12], pr=outcome.pr, title=outcome.title, lines_changed=lines,
        signals=signals, merged_at=outcome.merged_at, weight=weight, repo=name,
        files_changed=files, churn=_churn(repo, parent, paths), gate=card.gate,
        fingerprint=card.fingerprint, risk_by_dimension=risk, positive=outcome.positive,
        positive_any=outcome.positive_any, positive_review=outcome.positive_review,
        labels=[f"{lab.level} {lab.kind} by {lab.by} after {lab.days:g}d"
                for lab in outcome.labels],
    )  # fmt: skip


def run(
    repo: Path,
    count: int,
    head: str = "HEAD",
    runs: int = 2,
    only: list[str] | None = None,
    include_censored: bool = False,
    window_days: int = 180,
    progress: Callable[[str], None] | None = None,
) -> tuple[list[Row], Metrics]:
    """Score the newest ``count`` merged code PRs whose outcome is known, newest first.
    (``forge.replay`` adds case-control sampling, resuming and parallel workers.)"""
    ledger = outcomes.label(repo, head, window_days=window_days)
    rows: list[Row] = []
    for outcome in reversed(ledger):
        if len(rows) >= count:
            break
        if outcome.censored and not include_censored:
            continue
        parent = _changes_code(repo, outcome)
        if parent is None:
            continue
        rows.append(score_one(repo, outcome, parent, runs, only))
        if progress:
            progress(f"{outcome.sha[:12]} {rows[-1].gate} "
                     f"{'positive' if outcome.positive else ''}")  # fmt: skip
    return rows, metrics(rows)


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.1f}%"


def _section(m: Metrics, heading: str) -> list[str]:
    return [
        f"## {heading}",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Catch rate | {_pct(m.catch_rate)} ({m.caught} of {m.positives}) |",
        f"| Review load | {_pct(m.review_load)} ({m.flagged} of {m.prs} replayed) |",
        f"| Precision | {_pct(m.precision)} |",
        f"| PRs reviewed per regression caught | {m.reviewed_per_catch or 'n/a'} |",
        f'| Catch rate of "flag the {m.flagged} largest PRs" | {_pct(m.size_catch_rate)} |',
        f'| Catch rate of "flag the {m.flagged} most-churned" | {_pct(m.churn_catch_rate)} |',
        f"| Lift over size | {_pct(m.lift_over_size)} |",
        f"| Lift over churn | {_pct(m.lift_over_churn)} |",
        "",
        "| Predictor | AUC (0.5 = chance) |",
        "|---|---|",
        *[f"| {k} | {'n/a' if v is None else f'{v:.3f}'} |" for k, v in m.auc.items()],
        "",
        "| Risk decile (1 = least risky) | PRs | Positives |",
        "|---|---|---|",
        *[f"| {d} | {n} | {p} |" for d, n, p in m.risk_deciles],
        "",
    ]


def _cell(text: str) -> str:
    """``text`` for one Markdown table cell: on one line, with ``|`` escaped, so a PR title
    such as ``Support a | b`` doesn't split into an extra cell that GitHub drops."""
    return " ".join(text.splitlines()).replace("|", "\\|")


def report(rows: list[Row], m: Metrics, title: str, m_any: Metrics | None = None) -> str:
    lines = [
        f"# Backtest: {title}",
        "",
        f'{m.prs} merged PRs scored as the gate would have scored them. "Flagged" means '
        "REVIEW or BLOCK: sent to a person before merge.",
        "",
        *(
            [
                f"Case-control replay: every labelled PR plus a sample of clean ones, weighted to "
                f"stand for {m.population:g} merged PRs; rates and AUCs are weighted.",
                "",
            ]
            if abs(m.population - m.prs) > 0.5
            else []
        ),
        *_section(m, "Headline: reverted or regression-linked (L1 + L2)"),
    ]
    if m_any is not None:
        lines += _section(
            m_any, "Robustness: any label, including SZZ and other medium-confidence labels"
        )
    lines += [
        "## Labelled PRs",
        "",
        "| PR | Commit | Gate | Labels | Title |",
        "|---|---|---|---|---|",
        *[f"| {r.pr} | `{r.sha}` | {r.gate} | {_cell('; '.join(r.labels))} | {_cell(r.title)} |"
          for r in rows if r.positive_any],
        "",
    ]  # fmt: skip
    return "\n".join(lines)


def write(rows: list[Row], m: Metrics, out: Path, title: str) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    with (out / "backtest.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row.model_dump(mode="json"), sort_keys=True) + "\n")
    m_any = metrics(rows, any_label=True)
    both = {"headline": m.model_dump(mode="json"), "any_label": m_any.model_dump(mode="json")}
    (out / "metrics.json").write_text(
        json.dumps(both, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    path = out / "backtest.md"
    path.write_text(report(rows, m, title, m_any), encoding="utf-8")
    return path
