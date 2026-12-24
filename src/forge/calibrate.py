"""Calibrate dimensions on backtest rows: fit, choose thresholds, evaluate once.

Input: rows from ``forge backtest`` (one per merged PR, with every signal's raw value and
its outcome), from one or more repositories. The rows are ordered by merge time and split
60 / 20 / 20: fit on the oldest, choose review thresholds on the middle, and evaluate once
on the newest. Everything is deterministic (fixed split, fixed bootstrap seed).

Nothing here changes a score. The output is a **proposal**: new anchors and weights per
dimension, the evidence for them, and the go / no-go criteria of docs/validation-plan.md.
Adopting it means writing new spec versions by hand, through a reviewed PR. With too few
positive labels the fit is refused and only diagnostics are reported.
"""

from __future__ import annotations

import argparse
import math
import random
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, Field

from forge.backtest import Row, auc

MIN_POSITIVES = 30


class SignalFit(BaseModel):
    id: str
    auc: float | None  # this signal alone, on all rows
    weight: float  # fitted, non-negative, before normalising
    proposed_weight: float  # share of the dimension's fitted weight
    good: float | None  # proposed anchors: the 10th and 90th percentiles, riskiness-ordered
    bad: float | None


class DimensionFit(BaseModel):
    id: str
    signals: list[SignalFit] = Field(default_factory=list)
    threshold: float | None = None  # riskiness 0..1 above which to send to review
    test_auc: float | None = None
    size_auc: float | None = None
    lift: float | None = None
    lift_ci: tuple[float, float] | None = None
    test_catch_rate: float | None = None
    test_review_load: float | None = None


class Calibration(BaseModel):
    rows: int
    positives: int
    split: tuple[int, int, int]
    fitted: bool
    reason: str = ""
    review_budget: float
    dimensions: list[DimensionFit] = Field(default_factory=list)
    go: dict[str, bool | None] = Field(default_factory=dict)


def _riskiness(cell: dict[str, float | None]) -> float | None:
    """0 at the signal's good anchor, 1 at its bad anchor (clamped)."""
    raw, good, bad = cell.get("raw"), cell.get("good"), cell.get("bad")
    if raw is None or good is None or bad is None or good == bad:
        return None
    return min(1.0, max(0.0, (raw - good) / (bad - good)))


def _quantile(values: list[float], q: float, weights: list[float] | None = None) -> float:
    """The ``q`` quantile; with weights, the first value whose cumulative weight reaches it."""
    if weights is None:
        ordered = sorted(values)
        return ordered[min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))]
    pairs = sorted(zip(values, weights, strict=True))
    target, seen = q * sum(weights), 0.0
    for value, w in pairs:
        seen += w
        if seen >= target - 1e-9:
            return value
    return pairs[-1][0]


def _matrix(rows: Sequence[Row], dim: str, ids: list[str]) -> list[list[float]]:
    """Riskiness per signal, missing values replaced by that signal's median."""
    cols: list[list[float | None]] = [
        [_riskiness(r.signals.get(dim, {}).get(s, {})) for r in rows] for s in ids
    ]
    filled: list[list[float]] = []
    for col in cols:
        present = [v for v in col if v is not None]
        median = _quantile(present, 0.5) if present else 0.0
        filled.append([median if v is None else v for v in col])
    return [list(x) for x in zip(*filled, strict=True)] if filled else [[] for _ in rows]


def _logistic(x: list[list[float]], y: list[bool], size: list[float], sw: list[float],
              steps: int = 400, l2: float = 0.01) -> list[float]:  # fmt: skip
    """Non-negative signal weights from a logistic fit that also controls for PR size.

    Projected gradient descent: signal weights are clipped at 0 (a signal may only count
    the way it already claims), the size term and the intercept are free. Signals that
    add nothing beyond size end at 0.
    """
    n, k = len(x), len(x[0]) if x else 0
    w, b, c = [0.0] * k, 0.0, 0.0
    rate = 0.5
    pos = sum(w_ for w_, y_ in zip(sw, y, strict=True) if y_) or 1.0
    balance = (sum(sw) - pos) / pos  # weight positives up: they are rare
    for _ in range(steps):
        gw, gb, gc = [0.0] * k, 0.0, 0.0
        for i in range(n):
            z = b + c * size[i] + sum(w[j] * x[i][j] for j in range(k))
            p = 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))
            err = (p - (1.0 if y[i] else 0.0)) * (balance if y[i] else 1.0) * sw[i]
            for j in range(k):
                gw[j] += err * x[i][j]
            gb += err
            gc += err * size[i]
        w = [max(0.0, w[j] - rate * (gw[j] / n + l2 * w[j])) for j in range(k)]
        b -= rate * gb / n
        c -= rate * gc / n
    return w


def _size(rows: Sequence[Row]) -> list[float]:
    return [math.log1p(r.lines_changed) for r in rows]


def _score(x: list[list[float]], weights: list[float]) -> list[float]:
    total = sum(weights) or 1.0
    return [sum(w * v for w, v in zip(weights, row, strict=True)) / total for row in x]


def _bootstrap_lift(scores: list[float], size: list[float], y: list[bool], sw: list[float],
                    rounds: int = 500) -> tuple[float, float] | None:  # fmt: skip
    """95% interval of AUC(scores) - AUC(size), by a paired bootstrap with a fixed seed."""
    rng = random.Random(20261219)  # noqa: S311 - a fixed seed, for a reproducible interval
    n = len(y)
    diffs: list[float] = []
    for _ in range(rounds):
        idx = [rng.randrange(n) for _ in range(n)]
        ys, ws = [y[i] for i in idx], [sw[i] for i in idx]
        a = auc([scores[i] for i in idx], ys, ws)
        s = auc([size[i] for i in idx], ys, ws)
        if a is not None and s is not None:
            diffs.append(a - s)
    if len(diffs) < rounds // 2:
        return None
    return round(_quantile(diffs, 0.025), 4), round(_quantile(diffs, 0.975), 4)


def _threshold(scores: list[float], budget: float, sw: list[float]) -> float:
    """The riskiness above which at most ``budget`` of PRs (by weight) are flagged.

    Only scores strictly above it are flagged: riskiness is clamped to 0..1, so many PRs tie
    at the same value, and flagging the tie at the quantile could send every PR to review.
    """
    return _quantile(scores, 1 - budget, sw) if scores else 1.0


def _w(rows: Sequence[Row]) -> list[float]:
    return [r.weight for r in rows]


def _fit_dimension(dim: str, fit: list[Row], pick: list[Row], test: list[Row],
                   budget: float, label: str) -> DimensionFit:  # fmt: skip
    ids = sorted({s for r in fit for s in r.signals.get(dim, {})})

    def y_of(r: Row) -> bool:
        return r.positive_any if label == "any" else r.positive

    if not ids:
        return DimensionFit(id=dim)
    x_fit = _matrix(fit, dim, ids)
    weights = _logistic(x_fit, [y_of(r) for r in fit], _size(fit), _w(fit))
    total = sum(weights)
    every = fit + pick + test
    x_all = _matrix(every, dim, ids)
    y_all = [y_of(r) for r in every]
    signals = []
    for j, sid in enumerate(ids):
        raws = [r.signals[dim][sid]["raw"] for r in fit if r.signals.get(dim, {}).get(sid)]
        present = [float(v) for v in raws if v is not None]
        first = next(r.signals[dim][sid] for r in fit if sid in r.signals.get(dim, {}))
        rising = (first.get("bad") or 0.0) >= (first.get("good") or 0.0)
        lo, hi = (_quantile(present, 0.1), _quantile(present, 0.9)) if present else (None, None)
        signals.append(SignalFit(
            id=sid, auc=auc([row[j] for row in x_all], y_all, _w(every)),
            weight=round(weights[j], 4),
            proposed_weight=round(weights[j] / total, 3) if total else 0.0,
            good=lo if rising else hi, bad=hi if rising else lo,
        ))  # fmt: skip
    if not total:
        return DimensionFit(id=dim, signals=signals)
    threshold = _threshold(_score(_matrix(pick, dim, ids), weights), budget, _w(pick))
    test_scores = _score(_matrix(test, dim, ids), weights)
    y_test = [y_of(r) for r in test]
    flagged = [s > threshold for s in test_scores]
    tw = _w(test)
    positives = sum(w for w, y in zip(tw, y_test, strict=True) if y)
    size_test = _size(test)
    a, s = auc(test_scores, y_test, tw), auc(size_test, y_test, tw)
    return DimensionFit(
        id=dim, signals=signals, threshold=round(threshold, 4), test_auc=a, size_auc=s,
        lift=round(a - s, 4) if a is not None and s is not None else None,
        lift_ci=_bootstrap_lift(test_scores, size_test, y_test, tw),
        test_catch_rate=round(sum(w for f, y, w in zip(flagged, y_test, tw, strict=True)
                                  if f and y) / positives, 4) if positives else None,
        test_review_load=round(sum(w for f, w in zip(flagged, tw, strict=True) if f)
                               / sum(tw), 4) if test else None,
    )  # fmt: skip


def _go(dims: list[DimensionFit]) -> dict[str, bool | None]:
    best = max((d for d in dims if d.test_auc is not None), key=lambda d: d.test_auc or 0.0,
               default=None)  # fmt: skip
    if best is None:
        return {}
    return {
        "auc_at_least_0.70": (best.test_auc or 0) >= 0.70,
        "lift_over_size_0.05_ci_excludes_0": bool(
            best.lift is not None and best.lift >= 0.05 and best.lift_ci and best.lift_ci[0] > 0
        ),
        "half_caught_within_budget": (best.test_catch_rate or 0) >= 0.5,
    }


def check_budget(budget: float) -> float:
    """``budget`` if it is a share of PRs (more than 0, at most 1); ValueError otherwise.

    A percentage (``20`` for 20%) would put the threshold at the lowest score and send
    every PR to review, and 0, a negative or NaN at the highest, so it is refused.
    """
    if not 0 < budget <= 1:
        raise ValueError(
            "review budget must be a share of PRs above 0 and at most 1 (0.2 for 20%), "
            f"got {budget:g}"
        )
    return budget


def budget_arg(text: str) -> float:
    """``--budget`` for argparse: a float that ``check_budget`` accepts."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    try:
        return check_budget(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def run(rows: list[Row], review_budget: float = 0.2, label: str = "headline",
        min_positives: int = MIN_POSITIVES) -> Calibration:  # fmt: skip
    """Split by merge time, fit each dimension, and evaluate once on the newest 20%."""
    check_budget(review_budget)
    ordered = sorted(rows, key=lambda r: (r.merged_at, r.sha))
    n = len(ordered)
    a, b = int(n * 0.6), int(n * 0.8)
    fit, pick, test = ordered[:a], ordered[a:b], ordered[b:]
    y = [(r.positive_any if label == "any" else r.positive) for r in ordered]
    result = Calibration(rows=n, positives=sum(y), split=(len(fit), len(pick), len(test)),
                         fitted=False, review_budget=review_budget)  # fmt: skip
    fit_pos = sum((r.positive_any if label == "any" else r.positive) for r in fit)
    test_pos = sum((r.positive_any if label == "any" else r.positive) for r in test)
    need = (max(1, min_positives), max(5, min_positives // 4))  # never fit on no positives
    if fit_pos < need[0] or test_pos < need[1]:
        result.reason = (f"too few positive labels to fit: {fit_pos} in the fit split and "
                         f"{test_pos} in the test split (need {need[0]} and {need[1]}); "
                         "add repositories or label sets")  # fmt: skip
        dims = sorted({d for r in ordered for d in r.signals})
        result.dimensions = [_diagnostics(dim, ordered, label) for dim in dims]
        return result
    dims = sorted({d for r in ordered for d in r.signals})
    result.dimensions = [_fit_dimension(d, fit, pick, test, review_budget, label) for d in dims]
    result.fitted = True
    result.go = _go(result.dimensions)
    return result


def _diagnostics(dim: str, rows: list[Row], label: str) -> DimensionFit:
    """Per-signal AUC on all rows, without fitting anything."""
    ids = sorted({s for r in rows for s in r.signals.get(dim, {})})
    x = _matrix(rows, dim, ids)
    y = [(r.positive_any if label == "any" else r.positive) for r in rows]
    return DimensionFit(
        id=dim, size_auc=auc(_size(rows), y, _w(rows)),
        signals=[SignalFit(id=s, auc=auc([row[j] for row in x], y, _w(rows)), weight=0.0,
                           proposed_weight=0.0, good=None, bad=None)
                 for j, s in enumerate(ids)],
    )  # fmt: skip


def markdown(c: Calibration) -> str:
    def f(v: Any) -> str:
        return "n/a" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v))

    lines = [
        "# Calibration proposal", "",
        f"{c.rows} merged PRs, {c.positives} positive; split {c.split[0]} fit / {c.split[1]} "
        f"thresholds / {c.split[2]} test (by merge time); review budget {c.review_budget:.0%}.",
        "",
    ]  # fmt: skip
    if not c.fitted:
        note = "Diagnostics only: each signal's AUC on all rows (0.5 = chance)."
        lines += [f"**Not fitted:** {c.reason}.", "", note, ""]
    for d in c.dimensions:
        lines += [f"## {d.id}", ""]
        if c.fitted:
            lines += [f"Test AUC {f(d.test_auc)} vs size {f(d.size_auc)}; lift {f(d.lift)} "
                      f"(95% CI {d.lift_ci or 'n/a'}); catch rate {f(d.test_catch_rate)} "
                      f"at review load {f(d.test_review_load)}; review above {f(d.threshold)}.",
                      ""]  # fmt: skip
        else:
            lines += [f"Size alone: AUC {f(d.size_auc)}.", ""]
        lines += ["| Signal | AUC | Proposed weight | Proposed good | Proposed bad |",
                  "|---|---|---|---|---|"]  # fmt: skip
        lines += [f"| {s.id} | {f(s.auc)} | {f(s.proposed_weight)} | {f(s.good)} | {f(s.bad)} |"
                  for s in d.signals]  # fmt: skip
        lines.append("")
    if c.go:
        lines += ["## Go / no-go", ""] + [f"- {k}: {'yes' if v else 'no'}" for k, v in c.go.items()]
    lines += ["", "Adopting a proposal means writing new spec versions (never editing locked "
              "ones) in a reviewed PR."]  # fmt: skip
    return "\n".join(lines) + "\n"
