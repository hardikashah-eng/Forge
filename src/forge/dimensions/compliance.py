"""Compliance as a scorecard dimension: wraps the compliance engine (forge.compliance)."""

from __future__ import annotations

from forge import compliance
from forge.context import Context
from forge.dimensions import Dimension, DimensionResult, Item, Signal
from forge.spec import Spec


class Compliance(Dimension):
    id = "compliance"
    title = "Compliance"
    order = 90
    spec_file = "scoring/compliance.v2.md"
    spec_sha256 = "790d46ec170ed78cf7a3052441d65e0dfb2f6e8879115e1794620a41773c63f1"

    def score(self, ctx: Context, spec: Spec) -> DimensionResult:
        verdict = compliance.check_in(ctx)
        result = self.new_result(
            spec,
            score=verdict.score,
            gate=verdict.gate,
            reasons=[] if verdict.gate == "pass" else list(verdict.reasons),
            incomplete=list(verdict.incomplete_evidence),
            extra={"verdict": verdict.model_dump(mode="json")},
        )
        for lang in verdict.languages:
            for tier in ("defect", "hygiene", "cosmetic"):
                count = sum(1 for s in lang.new if s.finding.tier == tier)
                points = getattr(lang.tiers, tier)
                result.signals.append(
                    Signal(
                        id=f"{lang.language}.{tier}",
                        label=f"{lang.language} {tier} findings",
                        raw=float(count),
                        good=0,
                        bad=0,
                        weight=0,
                        points=float(points),
                        detail="capped" if getattr(lang.tiers, f"{tier}_capped", False) else "",
                    )
                )
            for scored in lang.new:
                f = scored.finding
                if f.tier == "defect":
                    result.items.append(
                        Item(
                            signal=f"{lang.language}.defect",
                            path=f.path,
                            line=f.line,
                            message=f"−{scored.penalty} {f.code}: {f.message}",
                        )
                    )
        if verdict.test_bypass:
            result.signals.append(
                Signal(
                    id="tests.bypass",
                    label="changes that stop tests running or failing CI",
                    raw=float(len(verdict.test_bypass)),
                    good=0,
                    bad=0,
                    weight=0,
                    points=float(sum(s.penalty for s in verdict.test_bypass)),
                    detail="declared" if verdict.test_changes_declared else "",
                )
            )
            for scored in verdict.test_bypass:
                f = scored.finding
                result.items.append(
                    Item(
                        signal="tests.bypass",
                        path=f.path,
                        line=f.line,
                        message=f"−{scored.penalty} {f.code}: {f.message}",
                    )
                )
        return result
