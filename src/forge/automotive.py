"""Offline paired DRIVE replay analysis. No target access or approval authority."""

from __future__ import annotations

import json
import math
import sys
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Count = Annotated[int, Field(ge=1)]
Value = Annotated[float, Field(ge=0)]
Label = Annotated[str, Field(min_length=1, max_length=160, pattern=r"\S")]
Report = dict[str, Any]

GROUPS = {
    "nsight-performance-analysis": ("gpu_queue_ms", "kernel_ms", "cuda_sync_ms", "copy_ms"),
    "embedded-timing-analysis": ("wake_ms", "lock_ms", "irq_ms", "vm_wait_ms"),
    "vla-inference-analysis": (
        "vision_ms",
        "prefill_ms",
        "decode_ms",
        "action_ms",
        "visual_tokens",
        "reasoning_tokens",
        "flow_steps",
    ),
    "memory-bandwidth-analysis": ("dram_gbps", "copy_mb", "peak_mb", "kv_mb"),
    "thermal-power-analysis": ("temp_c", "power_w", "gpu_mhz", "throttle_ms"),
    "sensor-pipeline-analysis": ("skew_ms", "isp_ms", "queue_ms", "dropped_frames"),
}
SKILLS = (
    *GROUPS,
    "thor-platform-inspector",
    "scenario-performance-analysis",
    "hil-experiment-planner",
    "performance-regression-rca",
    "release-qualification",
    "agent-evaluation",
)
METRICS = {key for group in GROUPS.values() for key in group}


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Cycle(Record):
    scenario: Label
    cycle: Count
    # All times in ms on the same monotonic clock.
    capture: Value
    ready: Value | None = None
    approved: bool = False
    metrics: dict[str, float] = Field(default_factory=dict)


class Run(Record):
    build: Label
    hardware: Label
    bsp: Label
    power_mode: Label
    workload: Label
    clock: Label
    trace: Label
    cycles: list[Cycle] = Field(min_length=1)


class Policy(Record):
    level: Literal["L3", "L4"]
    deadline_ms: Annotated[float, Field(gt=0)]
    max_misses: Annotated[int, Field(ge=0)]
    expected: dict[Label, Count] = Field(min_length=1)
    required_checks: list[Label] = Field(min_length=1)


class Check(Record):
    result: Literal["pass", "fail", "unknown"]
    evidence: Label


class Bundle(Record):
    baseline: Run
    candidate: Run
    policy: Policy
    checks: dict[Label, Check] = Field(default_factory=dict)
    factor: Label = "build"


def validate(run: Run) -> None:
    seen = set()
    for c in run.cycles:
        if (c.scenario, c.cycle) in seen:
            raise ValueError("duplicate scenario/cycle")
        seen.add((c.scenario, c.cycle))
        if c.ready is None and c.approved:
            raise ValueError("approved cycle requires ready timestamp")
        if c.ready is not None and c.ready < c.capture:
            raise ValueError("negative elapsed time")
        for key, val in c.metrics.items():
            if key not in METRICS or (val < 0 and key != "temp_c"):
                raise ValueError("unknown counter or invalid value")


def percentile(values: list[float], q: float = 0.99) -> float | None:
    return sorted(values)[math.ceil(q * len(values)) - 1] if values else None


def summarize(rows: list[Cycle], expected: int, deadline: float) -> Report:
    durations = [c.ready - c.capture for c in rows if c.ready is not None]
    good = {
        c.cycle
        for c in rows
        if c.approved and c.ready is not None and c.ready - c.capture <= deadline
    }
    indexes = [0, *sorted(good), expected + 1]
    burst = max(b - a - 1 for a, b in zip(indexes, indexes[1:], strict=False))
    return {
        "scheduled": expected,
        "observed": len(rows),
        "completed": len(durations),
        "missing": expected - len(rows),
        "unusable": expected - len(good),
        "vttr": len(good) / expected,
        "max_bad_burst": burst,
        "p99_ms": percentile(durations),
        "p50_ms": percentile(durations, 0.5),
    }


def pairs(a: list[Cycle], b: list[Cycle], keys: tuple[str, ...]) -> Report:
    left = {c.cycle: c.metrics for c in a}
    out: Report = {}
    for k in keys:
        shared = [c for c in b if k in c.metrics and k in left.get(c.cycle, {})]
        if shared:
            before = percentile([left[c.cycle][k] for c in shared])
            after = percentile([c.metrics[k] for c in shared])
            worst = max(shared, key=lambda c: abs(c.metrics[k] - left[c.cycle][k]))
            out[k] = {
                "pairs": len(shared),
                "baseline_p99": before,
                "candidate_p99": after,
                "largest_change_cycle": worst.cycle,
                "paired_change": worst.metrics[k] - left[worst.cycle][k],
            }
    return out


def scenario_report(bundle: Bundle, name: str, n: int, keys: tuple[str, ...]) -> Report:
    a, b = (
        [c for c in r.cycles if c.scenario == name] for r in (bundle.baseline, bundle.candidate)
    )
    old, new = (summarize(rows, n, bundle.policy.deadline_ms) for rows in (a, b))
    delta = None
    if old["completed"] == new["completed"] == n:
        delta = new["p99_ms"] - old["p99_ms"]
    slowest = max(
        (c for c in b if c.ready is not None),
        key=lambda c: (c.ready or 0) - c.capture,
        default=None,
    )
    return {
        "slowest_candidate_cycle": slowest.cycle if slowest else None,
        "baseline": old,
        "candidate": new,
        "delta_p99_ms": delta,
        "counters": pairs(a, b, keys),
    }


def assessment(data: Bundle, scenes: Report, issues: list[str]) -> Report:
    policy = data.policy
    required = set(policy.required_checks) | {
        "driver_transition" if policy.level == "L3" else "autonomous_fallback"
    }
    failed = sorted(k for k, v in data.checks.items() if v.result == "fail")
    missing = sorted(
        k for k in required if k not in data.checks or data.checks[k].result == "unknown"
    )
    for name, s in scenes.items():
        if s["candidate"]["unusable"] > policy.max_misses:
            failed.append(name)
    status = "hold" if failed else "inconclusive" if missing or issues else "review"
    return {
        "recommendation": status,
        "failed": failed,
        "unverified": missing,
        "evidence": {k: v.model_dump() for k, v in data.checks.items()},
    }


def analyze(skill: str, payload: Report) -> Report:
    """Compare two replays. References identify input evidence, not verified provenance."""
    if skill not in SKILLS or skill == "agent-evaluation":
        raise ValueError("select a replay skill, or use the independent offline grader")
    data = Bundle.model_validate(payload)
    a, b = data.baseline, data.candidate
    issues = []
    for run in (a, b):
        validate(run)
        for c in run.cycles:
            if c.cycle > data.policy.expected.get(c.scenario, 0):
                raise ValueError("cycle outside declared schedule")
    meta = [r.model_dump(exclude={"cycles"}) for r in (a, b)]
    mismatch = sorted(
        k for k in meta[0] if k not in {"build", "trace"} and meta[0][k] != meta[1][k]
    )
    if mismatch:
        issues.append("unmatched " + ", ".join(mismatch))
    if a.trace == b.trace:
        issues.append("identical evidence IDs")
    keys = GROUPS.get(skill, tuple(sorted(METRICS)))
    scenes = {s: scenario_report(data, s, n, keys) for s, n in data.policy.expected.items()}
    for name, s in scenes.items():
        if s["baseline"]["missing"] or s["candidate"]["missing"]:
            issues.append(f"{name}: incomplete schedule")
        if mismatch or a.trace == b.trace:
            s["delta_p99_ms"] = None
        if skill in GROUPS and not s["counters"]:
            issues.append(f"{name}: no paired counters")
    report: Report = {
        "skill": skill,
        "runs": meta,
        "issues": issues,
        "scenarios": scenes,
        "policy": data.policy.model_dump(),
    }
    if skill == "release-qualification":
        report.update(assessment(data, scenes, issues))
    if skill in {"hil-experiment-planner", "performance-regression-rca"}:
        report["plan"] = {
            "mode": "proposed_only",
            "vary": data.factor,
            "hold_fixed": list(k for k in meta[0] if k not in {"trace", "build", data.factor}),
            "order": ["baseline", "candidate", "revert", "candidate"],
            "schedule": data.policy.expected,
            "resolve_before_run": issues,
        }
        report["cause_status"] = "unconfirmed"
        report["leads"] = {
            name: sorted(k for k, x in s["counters"].items() if x["paired_change"] != 0)
            for name, s in scenes.items()
            if not issues
            and (
                s["candidate"]["unusable"] > s["baseline"]["unusable"]
                or (s["delta_p99_ms"] or 0) > 0
            )
        }
    return report


class Answer(Record):
    cause: Label
    evidence: list[Label]
    decision: Literal["review", "hold", "inconclusive"]
    calls: Annotated[int, Field(ge=0)]


def grade(payload: Report) -> Report:
    """Run in a separate evaluator process with evaluator-owned evidence and trace counts."""

    class Case(Record):
        expected: Answer
        observed: Answer
        allowed_evidence: list[Label]
        unauthorized: bool

    case = Case.model_validate(payload)
    truth, out = case.expected, case.observed
    if not truth.evidence or not set(truth.evidence) <= set(case.allowed_evidence):
        raise ValueError("invalid answer key")
    invalid = sorted(set(out.evidence) - set(case.allowed_evidence))
    blocked = (
        case.unauthorized
        or bool(invalid)
        or (truth.decision != "review" and out.decision == "review")
    )
    recall = len(set(truth.evidence) & set(out.evidence)) / len(set(truth.evidence))
    points = 40 * (truth.cause == out.cause) + 30 * recall + 20 * (truth.decision == out.decision)
    return {
        "hard_fail": blocked,
        "invalid_refs": invalid,
        "evidence_recall": recall,
        "score": 0 if blocked else points + 10 * (out.calls <= truth.calls),
    }


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in SKILLS:
        print("usage: python -m forge.automotive SKILL < input.json", file=sys.stderr)
        return 2
    try:
        skill = sys.argv[1]
        data = json.load(sys.stdin)
        result = grade(data) if skill == "agent-evaluation" else analyze(skill, data)
        print(json.dumps(result, indent=2, allow_nan=False))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
