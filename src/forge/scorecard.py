"""The scorecard: every enabled dimension scored on the same inputs, plus one gate."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from pydantic import BaseModel

from forge import __version__, codemodel, custom_dimensions, demotion
from forge.context import Context, open_context
from forge.dimensions import DimensionResult, registry, worst
from forge.policy import GateLevel
from forge.testrun import Evidence


class Scorecard(BaseModel):
    forge_version: str = __version__
    base: str
    head: str
    policy_revision: str
    gate: GateLevel
    dimensions: list[DimensionResult]
    fingerprint: str

    def dimension(self, dimension_id: str) -> DimensionResult | None:
        return next((d for d in self.dimensions if d.id == dimension_id), None)


def available() -> list[str]:
    return [d.id for d in registry()]


def score_in(ctx: Context, only: list[str] | None = None) -> Scorecard:
    results: list[DimensionResult] = []
    for dimension in registry():
        if only and dimension.id not in only:
            continue
        settings = ctx.policy.dimensions.get(dimension.id)
        if settings is not None and not settings.enabled:
            continue
        results.append(dimension.run(ctx))
    results += [r for r in custom_dimensions.run_all(ctx, {r.id for r in results})
                if not only or r.id in only]  # fmt: skip
    results += _unknown_only(ctx, only)
    results = [demotion.apply(r, ctx.policy) for r in results]
    gate: GateLevel = worst("pass", *(r.gate for r in results))
    payload = {
        "forge_version": __version__,
        "base": ctx.compare_sha,
        "head": ctx.head_sha,
        "policy_revision": ctx.policy_sha,
        "policy": ctx.policy.model_dump(mode="json"),
        "dimensions": [r.model_dump(mode="json") for r in results],
        "gate": gate,
        "parsers": codemodel.grammar_versions(),  # parsing is part of what was measured
    }
    fingerprint = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return Scorecard(
        base=ctx.compare_sha,
        head=ctx.head_sha,
        policy_revision=ctx.policy_sha,
        gate=gate,
        dimensions=results,
        fingerprint=fingerprint,
    )


def _unknown_only(ctx: Context, only: list[str] | None) -> list[DimensionResult]:
    """A refused result when ``only`` names a dimension that neither Forge nor the policy's
    custom dimension files define. Without it a typo (``--only complexty``) scores nothing
    and the gate passes. A dimension the policy turns off is known, so it isn't refused."""
    known = set(available()) | {"custom_dimensions"}
    known |= {item.spec.id for item in custom_dimensions.load(ctx.policy_tree)[0]}
    unknown = sorted({d for d in only or [] if d not in known})
    if not unknown:
        return []
    return [DimensionResult(id="unknown_dimensions", title="Unknown dimensions",
                            direction="higher_is_better", score=None,
                            gate=ctx.policy.gate.on_check_error,
                            reasons=[f"no dimension is called {', '.join(unknown)}; have "
                                     f"{', '.join(sorted(known - {'custom_dimensions'}))}"],
                            incomplete=[f"unknown dimension {d!r}" for d in unknown])]  # fmt: skip


def score(
    repo: Path,
    base: str,
    head: str = "HEAD",
    policy_ref: str | None = None,
    only: list[str] | None = None,
    use_merge_base: bool = True,
    allow_exec: bool = False,
    test_evidence: Evidence | None = None,
) -> Scorecard:
    with open_context(
        repo,
        base,
        head,
        policy_ref,
        use_merge_base=use_merge_base,
        allow_exec=allow_exec,
        test_evidence=test_evidence,
    ) as ctx:
        return score_in(ctx, only)
