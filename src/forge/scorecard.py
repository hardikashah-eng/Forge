"""The scorecard: every enabled dimension scored on the same inputs, plus one gate."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel

from forge import __version__, callgraph, codemodel, custom_dimensions, demotion
from forge import spec as spec_mod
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
    # Shown for reviewers; not scored, not gating, not in the fingerprint (docs/call-graph.md)
    blast_radius: callgraph.BlastRadius | None = None

    def dimension(self, dimension_id: str) -> DimensionResult | None:
        return next((d for d in self.dimensions if d.id == dimension_id), None)


def available() -> list[str]:
    return [d.id for d in registry()]


def is_custom(spec_path: str) -> bool:
    """Whether a result's ``spec_path`` names a custom dimension's file (``.forge/dimensions/``
    in the policy revision) rather than a built-in's locked spec under ``spec/``."""
    parts = Path(spec_path).parts
    return parts[: len(custom_dimensions.DIRECTORY.parts)] == custom_dimensions.DIRECTORY.parts


def definition(repo: Path, policy_revision: str, result: DimensionResult) -> str:
    """The text that defines how ``result`` was scored: a built-in's locked spec, or a custom
    dimension's YAML file as it is at the policy revision that scored it. The file must be
    the one the result recorded (same SHA-256), or this raises ``SpecError``."""
    if not is_custom(result.spec_path):
        return spec_mod.read_bytes(result.spec_path).decode("utf-8")
    where = f"{policy_revision}:{Path(result.spec_path).as_posix()}"
    proc = subprocess.run(["git", "-C", str(repo), "cat-file", "blob", where],
                          capture_output=True, check=False)  # fmt: skip
    if proc.returncode != 0 or hashlib.sha256(proc.stdout).hexdigest() != result.spec_sha256:
        raise spec_mod.SpecError(
            f"{result.spec_path} at {policy_revision[:12]} isn't the file that scored "
            f"{result.id} (sha256 {result.spec_sha256[:12]})"
        )
    return proc.stdout.decode("utf-8")


def declared(repo: Path, policy_revision: str, result: DimensionResult) -> dict[str, Any]:
    """A dimension's own settings, such as its ``aggregate`` method and ``gates``: the
    params of a built-in's locked spec, or the fields of a custom dimension's file."""
    if not result.spec_path:
        return {}
    if not is_custom(result.spec_path):
        return dict(spec_mod.load(result.spec_path, result.spec_sha256).params)
    text = definition(repo, policy_revision, result)
    loaded = custom_dimensions.DimensionFile.model_validate(yaml.safe_load(text) or {})
    return loaded.model_dump(mode="json")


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
        blast_radius=_blast_radius(ctx),
    )


def _blast_radius(ctx: Context) -> callgraph.BlastRadius:
    """Measured after the fingerprint and the gate, so it can't change either. A tree it
    can't read is reported in the note, never as a failed check."""
    try:
        return callgraph.blast_radius(ctx)
    except (OSError, RecursionError, MemoryError) as exc:
        return callgraph.BlastRadius(note=f"not measured: {type(exc).__name__}")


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
