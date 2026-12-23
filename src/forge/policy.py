"""Gate policy: how incomplete evidence and each kind of finding affect the verdict.

The policy is read from ``.forge/policy.yaml`` on the trusted policy revision (the tip of
the target branch), never from the PR being judged.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

GateLevel = Literal["pass", "review", "block"]

# These gate on evidence (failed checks, weakened tests, scanner findings), not on how well a
# score predicts regressions, so the proof never measures them and policy can't demote them.
EVIDENCE_DIMENSIONS = frozenset({"compliance", "security"})


class ApprovalPolicy(BaseModel):
    """What turns a REVIEW verdict into a passing status: a human approval of that exact
    commit (and, with ``bind: verdict``, of that exact verdict)."""

    model_config = ConfigDict(extra="forbid")

    required: bool = True  # False: REVIEW passes the status on its own (not recommended)
    min_approvals: int = 1
    bind: Literal["commit", "verdict"] = "commit"
    # Logins whose approval counts. Empty: anyone with write access (OWNER, MEMBER or
    # COLLABORATOR), never the PR's author or a bot.
    approvers: list[str] = Field(default_factory=list)


class GatePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_below: int = 80
    # Fail closed: anything Forge could not verify is never a silent pass.
    on_unscored_language: GateLevel = "review"
    on_toolchain_mismatch: GateLevel = "block"
    on_check_error: GateLevel = "block"
    on_test_integrity: GateLevel = "review"
    on_dependency_gap: GateLevel = "pass"
    # A change that stops tests running (CI, runner config, coverage) without saying so
    # in a Forge-Test-Change trailer. Declared changes are always at least review.
    on_test_bypass: GateLevel = "block"
    # Checks that would run the PR's code (Rust builds) and need a --allow-exec sandbox.
    on_sandbox_required: GateLevel = "review"
    # Trusted test evidence (forge tests run): a test that fails at head but not at base,
    # evidence produced without isolation, and no evidence when the policy requires it.
    on_test_failure: GateLevel = "block"
    on_untrusted_test_evidence: GateLevel = "review"
    on_missing_test_evidence: GateLevel = "review"
    require_test_evidence: bool = False
    # REVIEW needs a human approval of the exact commit before the status turns green.
    review_approval: ApprovalPolicy = Field(default_factory=ApprovalPolicy)
    # Risk is only enforced with a reviewed .forge/risk-profile.yaml on the target branch;
    # without one every unit has the default criticality. True: no profile means review.
    require_risk_profile: bool = False
    # shadow: score and post every PR, record the verdict, but never hold or fail the status.
    mode: Literal["enforce", "shadow"] = "enforce"


class Caps(BaseModel):
    """Most points each low-impact tier can cost one language, so style noise can't drown
    out real defects. Other defects are never capped."""

    model_config = ConfigDict(extra="forbid")

    # A cap is a most-points figure, never negative: min() with a negative cap would hand
    # points back and lift a score past 100 (or, for integrity, erase real defects).
    cosmetic: int = Field(default=5, ge=0)
    hygiene: int = Field(default=15, ge=0)
    integrity: int = Field(default=40, ge=0)  # removed, skipped or weakened tests; gate applies


class Repeats(BaseModel):
    """The same finding code repeated across a PR mostly reflects one decision.

    The first ``full`` occurrences of a code cost full points; each later one costs
    ``then`` points. Every occurrence is still listed.
    """

    model_config = ConfigDict(extra="forbid")

    full: int = Field(default=3, ge=0)
    then: int = Field(default=1, ge=0)  # negative would make repeats raise the score


class DimensionPolicy(BaseModel):
    """Per-dimension switches. Gate thresholds may be tightened or loosened here; the
    formula itself lives in the dimension's locked spec and can't be changed by policy."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    # Scored and shown, but never gates: for dimensions that don't beat PR size in the proof.
    informational: bool = False
    gates: dict[str, Any] = Field(default_factory=dict)


DEFAULT_PROTECTED = [
    ".github/**",
    ".forge/**",
    "CODEOWNERS",
    "**/CODEOWNERS",
    "spec/**",
    "**/*.lock",
    "**/Dockerfile",
    "**/migrations/**",
]


class AutoApprovePolicy(BaseModel):
    """Approve low-risk PRs without a person. Off unless a repo turns it on.

    A PR qualifies only if every gate passes, its author is allowed (``authors``), a
    reviewed risk profile exists and puts every changed path at or below
    ``max_criticality``, it is at most ``max_lines`` changed lines, and no changed path is
    protected (``protected_paths``, plus every path CODEOWNERS covers when
    ``codeowners_protected``).
    """

    model_config = ConfigDict(extra="forbid")

    mode: Literal["off", "dry_run", "approve"] = "off"
    authors: Literal["onboarded_agents", "people", "anyone"] = "onboarded_agents"
    max_criticality: float = 0.3
    max_lines: int = 400
    protected_paths: list[str] = Field(default_factory=lambda: list(DEFAULT_PROTECTED))
    codeowners_protected: bool = True

    @model_validator(mode="after")
    def _criticality_is_a_number(self) -> AutoApprovePolicy:
        # NaN compares false with everything, so ``criticality > nan`` never holds and every
        # path would pass the criticality check. ``.inf`` still means "no limit", as written.
        if self.max_criticality != self.max_criticality:
            raise ValueError("auto_approve.max_criticality must be a number, not NaN")
        return self


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = 1
    gate: GatePolicy = Field(default_factory=GatePolicy)
    caps: Caps = Field(default_factory=Caps)
    repeats: Repeats = Field(default_factory=Repeats)
    dimensions: dict[str, DimensionPolicy] = Field(default_factory=dict)
    auto_approve: AutoApprovePolicy = Field(default_factory=AutoApprovePolicy)

    @model_validator(mode="after")
    def _evidence_always_gates(self) -> Policy:
        for dimension_id in sorted(EVIDENCE_DIMENSIONS & self.dimensions.keys()):
            if self.dimensions[dimension_id].informational:
                raise ValueError(f"{dimension_id} gates on evidence and can't be informational")
        return self


class LoadedPolicy(BaseModel):
    policy: Policy
    source: str | None  # sha256 of .forge/policy.yaml, or None when using defaults


def load(root: Path) -> LoadedPolicy:
    path = root / ".forge" / "policy.yaml"
    if not path.is_file():
        return LoadedPolicy(policy=Policy(), source=None)
    raw = path.read_bytes()
    return LoadedPolicy(
        policy=Policy.model_validate(yaml.safe_load(raw) or {}),
        source=hashlib.sha256(raw).hexdigest(),
    )
