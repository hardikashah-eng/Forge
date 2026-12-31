"""Gate policy: how incomplete evidence and each kind of finding affect the verdict.

The policy is read from ``.forge/policy.yaml`` on the trusted policy revision (the tip of
the target branch), never from the PR being judged.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

GateLevel = Literal["pass", "review", "block"]

# These gate on evidence (failed checks, weakened tests, scanner findings), not on how well a
# score predicts regressions, so the proof never measures them and policy can't demote them.
EVIDENCE_DIMENSIONS = frozenset({"compliance", "security"})

# Who posts the gate's status by default: the workflow's own GITHUB_TOKEN. Kept equal to
# ``github.DEFAULT_STATUS_CREATORS`` (a test checks), without importing github here.
DEFAULT_STATUS_CREATORS = ("github-actions[bot]",)
_LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})(?:\[bot\])?")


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
    # Logins whose REVIEW status `forge approve` trusts as the gate's own (GitHub). Add a
    # GitHub App's bot login, e.g. ``my-forge[bot]``, when the gate posts as that App. Only
    # list identities that nothing but the gate posts with: a status from any of them can
    # name the verdict that approvals are checked against.
    status_creators: list[str] = Field(
        default_factory=lambda: list(DEFAULT_STATUS_CREATORS), min_length=1
    )

    @model_validator(mode="after")
    def _plain_logins(self) -> ApprovalPolicy:
        bad = [login for login in self.status_creators if not _LOGIN.fullmatch(login)]
        if bad:
            raise ValueError(
                f"review_approval.status_creators: not a GitHub login: {bad!r} "
                "(letters, digits and hyphens, optionally ending in [bot]; no wildcards)"
            )
        return self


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
    # True: dimensions the published proof report found no better than PR size don't gate
    # unless the policy says so (DEFAULT_INFORMATIONAL, DEFAULT_RULES_ONLY). False: every
    # dimension gates as its locked spec says, as before.
    default_demotions: bool = True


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


# The only keys a threshold gate reads. ``*_below`` gates a higher-is-better score and
# ``*_above`` a lower-is-better one; ``null`` drops a gate the spec sets.
GATE_KEYS = ("review_below", "block_below", "review_above", "block_above")


def gate_problems(gates: dict[str, Any]) -> list[str]:
    """What in a ``gates`` map would never act as written: a key no gate reads, or a
    threshold that isn't a whole number (a gate reads it with ``int``, so 59.5 would act as 59)."""
    problems: list[str] = []
    for key, value in gates.items():
        if key not in GATE_KEYS:
            problems.append(f"unknown gate {key!r}; gates are {', '.join(GATE_KEYS)}")
        elif value is not None and not _whole(value):
            problems.append(f"gate {key}: {value!r} isn't a whole number; scores are whole numbers")
    return problems


def _whole(value: Any) -> bool:
    """Whether a threshold gate reads ``value`` as the number it says (it calls ``int``)."""
    if isinstance(value, bool):
        return False
    if isinstance(value, float):
        return value.is_integer()
    try:
        int(value)
    except (TypeError, ValueError):
        return False
    return isinstance(value, int | str)


class DimensionPolicy(BaseModel):
    """Per-dimension switches. Gate thresholds may be tightened or loosened here; the
    formula itself lives in the dimension's locked spec and can't be changed by policy.

    A gate key Forge doesn't read is refused here, so a typo can't look like a tightened
    gate. A key for the other direction (``review_below`` on Risk) is caught when the
    dimension is scored, where its direction is known, and fails closed there."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    # Scored and shown, but never gates: for dimensions that don't beat PR size in the proof.
    # None (unset): Forge's default for the dimension (DEFAULT_INFORMATIONAL).
    informational: bool | None = None
    # False: the score's thresholds don't gate, the dimension's own rules (an undeclared
    # break, a new import cycle) still do. None (unset): Forge's default (DEFAULT_RULES_ONLY).
    gate_on_score: bool | None = None
    gates: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _gates_that_act(self) -> DimensionPolicy:
        problems = gate_problems(self.gates)
        if problems:
            raise ValueError("; ".join(problems))
        return self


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
            if self.dimensions[dimension_id].gate_on_score is False:
                raise ValueError(f"{dimension_id} gates on evidence; its score always gates")
        return self


# Defaults from the first published proof report (docs/proof/2026-12-20.md): no dimension's
# score beat "flag the largest PRs". These six only predict, so they stop gating. Breaks and
# Structure also carry deterministic rules (an undeclared break with callers, a new import
# cycle): Breaks gates only on its rule, and Structure keeps its rule but not its score
# thresholds. Compliance (with test integrity) and Security gate on evidence and are never
# demoted. A policy setting for a dimension always wins over these defaults.
DEFAULTS_REPORT = "docs/proof/2026-12-20.md"
DEFAULT_INFORMATIONAL = frozenset(
    {"complexity", "maintainability", "readability", "reusability", "risk", "scope"}
)
DEFAULT_RULES_ONLY = frozenset({"structure"})


def _explicit(policy: Policy, dimension_id: str, field: str) -> bool | None:
    settings = policy.dimensions.get(dimension_id)
    return None if settings is None else getattr(settings, field)


def informational(dimension_id: str, policy: Policy) -> tuple[bool, bool]:
    """Whether the dimension is informational, and whether that came from Forge's defaults.

    The Risk default yields to ``gate.require_risk_profile``: a team that asked Risk to hold
    PRs without a reviewed profile has opted Risk back in."""
    explicit = _explicit(policy, dimension_id, "informational")
    if explicit is not None:
        return explicit, False
    if not policy.gate.default_demotions or dimension_id not in DEFAULT_INFORMATIONAL:
        return False, False
    if dimension_id == "risk" and policy.gate.require_risk_profile:
        return False, False
    return True, True


def score_gates(dimension_id: str, policy: Policy) -> bool:
    """Whether the dimension's score thresholds gate (its own rules always do)."""
    explicit = _explicit(policy, dimension_id, "gate_on_score")
    if explicit is not None:
        return explicit
    return not (policy.gate.default_demotions and dimension_id in DEFAULT_RULES_ONLY)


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
