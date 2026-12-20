"""Demotion: a dimension that didn't beat PR size in the proof is shown but never gates.

A policy marks it ``informational`` (``dimensions: {<id>: {informational: true}}``), read from
the target branch like the rest of the policy. Its score, signals and items stay the same;
only its effect on the gate goes away, and the scorecard says what it would have done.

``propose`` turns ``dimension-verdicts.json`` from ``forge proof-report`` into that policy
block. It only proposes: demoting or restoring a dimension is a reviewed policy change.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from forge.dimensions import DimensionResult
from forge.policy import EVIDENCE_DIMENSIONS, DimensionPolicy, Policy


def demoted(dimension_id: str, policy: Policy) -> bool:
    """Whether the policy marks this dimension informational."""
    settings = policy.dimensions.get(dimension_id)
    return settings is not None and settings.informational


def apply(result: DimensionResult, policy: Policy) -> DimensionResult:
    """Take a demoted dimension's gate away, saying on the scorecard what it would have been.

    A result without a formula hash was refused (a tampered spec, an unreadable custom
    dimension file): that is a broken check, not a weak predictor, so it still fails closed.
    """
    if not demoted(result.id, policy) or not result.spec_sha256:
        return result
    would = "" if result.gate == "pass" else f" (would be {result.gate.upper()})"
    result.reasons.insert(0, f"informational by policy, doesn't gate{would}")
    result.extra["informational"] = True
    result.extra["undemoted_gate"] = result.gate
    result.gate = "pass"
    return result


def load_verdicts(path: Path) -> dict[str, str]:
    """``dimension-verdicts.json`` from ``forge proof-report``; ValueError if it isn't one."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data:
        raise ValueError(f"{path}: expected a verdict per dimension")
    for dimension_id, verdict in data.items():
        if verdict not in ("gating", "informational"):
            raise ValueError(f"{path}: {dimension_id} has unknown verdict {verdict!r}")
    return data


def propose(verdicts: dict[str, str], policy: Policy) -> dict[str, DimensionPolicy]:
    """The policy's ``dimensions`` with each measured dimension's verdict applied.

    Other settings are kept, and so are dimensions the proof didn't measure.
    """
    proposed = dict(policy.dimensions)
    for dimension_id, verdict in sorted(verdicts.items()):
        if dimension_id in EVIDENCE_DIMENSIONS:
            continue
        current = proposed.get(dimension_id, DimensionPolicy())
        update = {"informational": verdict == "informational"}
        proposed[dimension_id] = current.model_copy(update=update)
    return proposed


def to_yaml(dimensions: dict[str, DimensionPolicy]) -> str:
    """The ``dimensions:`` block for .forge/policy.yaml, leaving out defaults."""
    block = {i: d.model_dump(exclude_defaults=True) for i, d in sorted(dimensions.items())}
    return yaml.safe_dump({"dimensions": {i: d for i, d in block.items() if d}})
