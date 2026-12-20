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

from forge import outcomes, scorecard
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
    positive: bool
    positive_any: bool
    labels: list[str] = Field(default_factory=list)


class Metrics(BaseModel):
    prs: int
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
    files = lines = 0
    paths: list[str] = []
    for row in _git(repo, "diff", "--numstat", base, head).splitlines():
        added, removed, path = row.split("\t", 2)
        files += 1
        paths.append(path)
        if added != "-":
            lines += int(added) + int(removed)
    return files, lines, paths


def _churn(repo: Path, base: str, paths: list[str]) -> int:
    if not paths:
        return 0
    when = int(_git(repo, "log", "-1", "--format=%ct", base).strip())
    log = _git(repo, "log", "--first-parent", f"--since={when - 90 * DAY}", "--format=%H",
               base, "--", *paths[:200])  # fmt: skip
    return len(log.split())


def auc(scores: Sequence[float], labels: Sequence[bool]) -> float | None:
    """Probability that a random positive scores riskier than a random negative (ties ½)."""
    pos = [s for s, y in zip(scores, labels, strict=True) if y]
    neg = [s for s, y in zip(scores, labels, strict=True) if not y]
    if not pos or not neg:
        return None
    wins = sum(1.0 if p > n else 0.5 if p == n else 0.0 for p in pos for n in neg)
    return round(wins / (len(pos) * len(neg)), 4)


def _top_k_catch(
    rows: list[Row], key: Callable[[Row], int], k: int, bad: Callable[[Row], bool]
) -> float | None:
    positives = sum(bad(r) for r in rows)
    if not positives:
        return None
    ranked = sorted(rows, key=lambda r: (-key(r), r.sha))[:k]
    return round(sum(bad(r) for r in ranked) / positives, 4)


def _diff(a: float | None, b: float | None) -> float | None:
    return round(a - b, 4) if a is not None and b is not None else None


def metrics(rows: list[Row], any_label: bool = False) -> Metrics:
    """Headline metrics use L1 + L2; ``any_label`` also counts SZZ (L3) as positive."""

    def bad(r: Row) -> bool:
        return r.positive_any if any_label else r.positive

    n = len(rows)
    positives = sum(bad(r) for r in rows)
    flagged = [r for r in rows if r.gate in ("review", "block")]
    caught = sum(bad(r) for r in flagged)
    catch = round(caught / positives, 4) if positives else None
    size = _top_k_catch(rows, lambda r: r.lines_changed, len(flagged), bad)
    churn = _top_k_catch(rows, lambda r: r.churn, len(flagged), bad)
    labels = [bad(r) for r in rows]
    dims = sorted({d for r in rows for d in r.risk_by_dimension})
    aucs: dict[str, float | None] = {
        "size (lines changed)": auc([r.lines_changed for r in rows], labels),
        "churn": auc([r.churn for r in rows], labels),
    }
    for dim in dims:
        scored = [(r.risk_by_dimension[dim], bad(r)) for r in rows if dim in r.risk_by_dimension]
        aucs[dim] = auc([s for s, _ in scored], [y for _, y in scored])
    deciles: list[tuple[int, int, int]] = []
    risk_rows = sorted((r for r in rows if "risk" in r.risk_by_dimension),
                       key=lambda r: (r.risk_by_dimension["risk"], r.sha))  # fmt: skip
    for d in range(10):
        part = risk_rows[d * len(risk_rows) // 10 : (d + 1) * len(risk_rows) // 10]
        if part:
            deciles.append((d + 1, len(part), sum(bad(r) for r in part)))
    return Metrics(
        prs=n, positives=positives, flagged=len(flagged), caught=caught, catch_rate=catch,
        review_load=round(len(flagged) / n, 4) if n else 0.0,
        precision=round(caught / len(flagged), 4) if flagged else None,
        reviewed_per_catch=round(len(flagged) / caught, 2) if caught else None,
        size_catch_rate=size, churn_catch_rate=churn,
        lift_over_size=_diff(catch, size), lift_over_churn=_diff(catch, churn),
        auc=aucs, risk_deciles=deciles,
    )  # fmt: skip


def _changes_code(repo: Path, outcome: Outcome) -> str | None:
    """The PR's parent, if it has one and changes code."""
    parents = _git(repo, "log", "-1", "--format=%P", outcome.sha).split()
    if not parents:
        return None
    changed = _git(repo, "diff", "--name-only", parents[0], outcome.sha).splitlines()
    return parents[0] if any(p.endswith(CODE_SUFFIXES) for p in changed) else None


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
    """Score the newest ``count`` merged code PRs whose outcome is known, newest first."""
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
        rows.append(Row(
            sha=outcome.sha[:12], pr=outcome.pr, title=outcome.title, lines_changed=lines,
            signals=signals, merged_at=outcome.merged_at,
            files_changed=files, churn=_churn(repo, parent, paths), gate=card.gate,
            fingerprint=card.fingerprint, risk_by_dimension=risk, positive=outcome.positive,
            positive_any=outcome.positive_any,
            labels=[f"{lab.level} {lab.kind} by {lab.by} after {lab.days:g}d"
                    for lab in outcome.labels],
        ))  # fmt: skip
        if progress:
            progress(f"{outcome.sha[:12]} {card.gate} {'positive' if outcome.positive else ''}")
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
        f"| Review load | {_pct(m.review_load)} ({m.flagged} of {m.prs}) |",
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


def report(rows: list[Row], m: Metrics, title: str, m_any: Metrics | None = None) -> str:
    lines = [
        f"# Backtest: {title}",
        "",
        f'{m.prs} merged PRs scored as the gate would have scored them. "Flagged" means '
        "REVIEW or BLOCK: sent to a person before merge.",
        "",
        *_section(m, "Headline: reverted or regression-linked (L1 + L2)"),
    ]
    if m_any is not None:
        lines += _section(m_any, "Robustness: any label, including SZZ (L1 + L2 + L3)")
    lines += [
        "## Labelled PRs",
        "",
        "| PR | Commit | Gate | Labels | Title |",
        "|---|---|---|---|---|",
        *[f"| {r.pr} | `{r.sha}` | {r.gate} | {'; '.join(r.labels)} | {r.title} |"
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
