"""Scorecard dimensions.

Each dimension is a module in this package with one ``Dimension`` subclass. Its formula,
anchors, weights and gates come from a locked spec file (see ``forge.spec``), and every
score comes with an explanation: the raw value of each signal, how it was normalized and
how many points it moved. Modules are discovered automatically, so adding a dimension
never edits a shared file.
"""

from __future__ import annotations

import importlib
import pkgutil
from abc import ABC, abstractmethod
from fractions import Fraction
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field

from forge import policy as policy_mod
from forge import spec as spec_mod
from forge.context import Context
from forge.policy import GateLevel
from forge.spec import Spec, SpecError

Direction = Literal["higher_is_better", "lower_is_better"]
_GATE_ORDER: dict[GateLevel, int] = {"pass": 0, "review": 1, "block": 2}


class Signal(BaseModel):
    id: str
    label: str
    raw: float | None  # None: could not be measured (dropped, weights rescaled)
    good: float
    bad: float
    weight: float
    normalized: float | None = None  # 1.0 = good anchor, 0.0 = bad anchor
    points: float = 0.0  # how many points this signal moved the score
    detail: str = ""


class Item(BaseModel):
    """One concrete thing behind a score: a function, file, import or symbol."""

    signal: str
    path: str
    line: int = 0
    message: str


class DimensionResult(BaseModel):
    id: str
    title: str
    direction: Direction
    score: int | None
    gate: GateLevel = "pass"
    reasons: list[str] = Field(default_factory=list)
    signals: list[Signal] = Field(default_factory=list)
    items: list[Item] = Field(default_factory=list)
    incomplete: list[str] = Field(default_factory=list)
    spec_path: str = ""
    spec_version: int = 0
    spec_sha256: str = ""
    extra: dict[str, Any] = Field(default_factory=dict)


def norm(raw: float, good: float, bad: float) -> Fraction:
    """1 at the good anchor, 0 at the bad anchor, linear between, clamped. Exact."""
    x, g, b = Fraction(str(raw)), Fraction(str(good)), Fraction(str(bad))
    if g == b:
        return Fraction(1) if x == g else Fraction(0)
    value = (x - b) / (g - b)
    return max(Fraction(0), min(Fraction(1), value))


def round_half_up(value: Fraction) -> int:
    return int((value + Fraction(1, 2)).__floor__())


def signal(spec: Spec, signal_id: str, raw: float | None, detail: str = "") -> Signal:
    """Build a signal from its definition in the spec's ``signals`` list."""
    for definition in spec.params.get("signals", []):
        if definition["id"] == signal_id:
            return Signal(
                id=signal_id,
                label=str(definition.get("label", signal_id)),
                raw=raw,
                good=float(definition["good"]),
                bad=float(definition["bad"]),
                weight=float(definition["weight"]),
                detail=detail,
            )
    raise SpecError(f"{spec.path} defines no signal {signal_id!r}")


def combine(signals: list[Signal], direction: Direction) -> tuple[int | None, bool]:
    """Weighted score per the spec recipe. Returns (score, partial).

    Signals with no raw value are dropped and the other weights rescaled; if more than
    half the weight is missing the score is ``None``.
    """
    total_weight = sum(Fraction(str(s.weight)) for s in signals)
    measured = [s for s in signals if s.raw is not None]
    measured_weight = sum(Fraction(str(s.weight)) for s in measured)
    partial = len(measured) < len(signals)
    if total_weight == 0 or measured_weight * 2 < total_weight or measured_weight == 0:
        return None, partial
    score = Fraction(0)
    for s in measured:
        if s.raw is None:
            continue
        n = norm(s.raw, s.good, s.bad)
        share = Fraction(str(s.weight)) / measured_weight
        part = 100 * share * (n if direction == "higher_is_better" else 1 - n)
        s.normalized = float(n)
        s.points = float(part)
        score += part
    return round_half_up(score), partial


def threshold_gate(
    score: int | None, direction: Direction, gates: dict[str, Any]
) -> tuple[GateLevel, str | None]:
    if score is None:
        return "pass", None
    if direction == "higher_is_better":
        if gates.get("block_below") is not None and score < int(gates["block_below"]):
            return "block", f"score {score} is below {gates['block_below']}"
        if gates.get("review_below") is not None and score < int(gates["review_below"]):
            return "review", f"score {score} is below {gates['review_below']}"
    else:
        if gates.get("block_above") is not None and score > int(gates["block_above"]):
            return "block", f"score {score} is above {gates['block_above']}"
        if gates.get("review_above") is not None and score > int(gates["review_above"]):
            return "review", f"score {score} is above {gates['review_above']}"
    return "pass", None


# The gate keys each direction reads; ``threshold_gate`` ignores the other two.
DIRECTION_GATES: dict[Direction, tuple[str, str]] = {
    "higher_is_better": ("review_below", "block_below"),
    "lower_is_better": ("review_above", "block_above"),
}


def misdirected(gates: dict[str, Any], direction: Direction) -> list[str]:
    """Gate keys a score in this direction never reads, such as ``review_below`` on a
    lower-is-better score: set, they would do nothing."""
    return sorted(k for k in gates if k not in DIRECTION_GATES[direction])


def apply_gates(
    result: DimensionResult,
    spec_gates: dict[str, Any],
    policy_gates: dict[str, Any],
    on_error: GateLevel,
    on_score: bool = True,
) -> None:
    """Gate ``result`` on its spec's thresholds with the policy's overrides on top.

    A policy key for the other direction fails closed (``on_error``, the policy's
    ``on_check_error``) instead of being ignored, so a gate a team believes it set can't
    silently do nothing.
    """
    wrong = misdirected(policy_gates, result.direction)
    if wrong:
        words = result.direction.replace("_", " ")
        read = " and ".join(DIRECTION_GATES[result.direction])
        refused = (f"policy gates {', '.join(wrong)} don't apply to {result.title}: "
                   f"it is {words}, so only {read} gate it")  # fmt: skip
        result.reasons.append(refused)
        result.incomplete.append(refused)
        result.gate = worst(result.gate, on_error)
    level, why = threshold_gate(result.score, result.direction, {**spec_gates, **policy_gates})
    if why and not on_score:
        # rules only: the threshold is reported, its own rules (set before this) still gate
        result.reasons.append(f"{why}; the score doesn't gate, only this dimension's rules do")
        result.extra["score_gate_off"] = level
        return
    if why:
        result.reasons.append(why)
    result.gate = worst(result.gate, level)


def worst(*levels: GateLevel) -> GateLevel:
    return max(levels, key=lambda level: _GATE_ORDER[level])


class Dimension(ABC):
    id: ClassVar[str]
    title: ClassVar[str]
    order: ClassVar[int] = 100
    spec_file: ClassVar[str]  # relative to spec/, e.g. "scoring/complexity.v1.md"
    spec_sha256: ClassVar[str]  # pinned hash of that file

    def run(self, ctx: Context) -> DimensionResult:
        try:
            spec = spec_mod.load(self.spec_file, self.spec_sha256)
        except SpecError as exc:
            return DimensionResult(
                id=self.id,
                title=self.title,
                direction="higher_is_better",
                score=None,
                gate=ctx.policy.gate.on_check_error,
                reasons=[f"refused to score: {exc}"],
                incomplete=[str(exc)],
                spec_path=self.spec_file,
            )
        result = self.score(ctx, spec)
        result.spec_path = spec.path
        result.spec_version = spec.version
        result.spec_sha256 = spec.sha256
        overrides = ctx.policy.dimensions.get(self.id)
        apply_gates(result, spec.params.get("gates", {}), overrides.gates if overrides else {},
                    ctx.policy.gate.on_check_error,
                    policy_mod.score_gates(self.id, ctx.policy))  # fmt: skip
        return result

    @abstractmethod
    def score(self, ctx: Context, spec: Spec) -> DimensionResult: ...

    def new_result(self, spec: Spec, **kwargs: Any) -> DimensionResult:
        direction: Direction = spec.params.get("direction", "higher_is_better")
        return DimensionResult(id=self.id, title=self.title, direction=direction, **kwargs)


def registry() -> list[Dimension]:
    """Every dimension in this package, in display order."""
    for module in pkgutil.iter_modules(__path__):
        importlib.import_module(f"{__name__}.{module.name}")
    found: list[Dimension] = []
    pending: list[type[Dimension]] = list(Dimension.__subclasses__())
    while pending:
        cls = pending.pop()
        pending.extend(cls.__subclasses__())
        if getattr(cls, "id", None) and not getattr(cls, "__abstractmethods__", None):
            found.append(cls())
    return sorted(found, key=lambda d: (d.order, d.id))
