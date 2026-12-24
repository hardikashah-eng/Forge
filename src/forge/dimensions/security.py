"""Security: scanner findings (SARIF) on lines the PR added. See the spec."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from forge import sarif
from forge.context import Context
from forge.dimensions import Dimension, DimensionResult, Item, Signal, worst
from forge.spec import Spec

SEVERITIES = ("critical", "high", "medium", "low")


def evidence_paths(spec: Spec) -> list[Path]:
    raw = os.environ.get(str(spec.params["evidence_env"]), "")
    return [Path(p) for p in raw.split(os.pathsep) if p.strip()]


def _labels(reports: list[Path]) -> dict[Path, str]:
    """Each distinct report (named twice, read once) -> its shortest trailing path that no
    other report shares: the base name unless two reports in different folders share it."""
    unique = sorted({Path(os.path.abspath(p)): p for p in reports}.values())
    labels: dict[Path, str] = {}
    for report in unique:
        parts = report.parts
        depth = 1
        while depth < len(parts) and any(
            other != report and other.parts[-depth:] == parts[-depth:] for other in unique
        ):
            depth += 1
        labels[report] = Path(*parts[-depth:]).as_posix()
    return labels


class Security(Dimension):
    id = "security"
    title = "Security"
    order = 15
    spec_file = "scoring/security.v1.md"
    spec_sha256 = "061a963b6bdff7646f40e15c8ef3c88692e57f974921732e9c21db23bbd56dd8"

    def score(self, ctx: Context, spec: Spec) -> DimensionResult:
        result = self.new_result(spec, score=None)
        reports = evidence_paths(spec)
        if not reports:
            result.incomplete.append("no SARIF evidence from CI; security not measured")
            return result
        findings = self._load(reports, result)
        if result.incomplete:  # named evidence that can't be read never passes silently
            result.gate = worst(result.gate, ctx.policy.gate.on_check_error)
            result.reasons.append("security evidence was named but can't be read")
            return result
        counted = self._count(ctx, spec, findings, result)
        points = spec.params["points"]
        result.score = min(100, sum(int(points[s]) * counted[s] for s in SEVERITIES))
        for s in SEVERITIES:
            result.signals.append(Signal(id=s, label=f"New {s} findings", raw=float(counted[s]),
                                         good=0, bad=1, weight=0,
                                         points=float(int(points[s]) * counted[s])))  # fmt: skip
        self._gate(spec, counted, result)
        return result

    @staticmethod
    def _load(reports: list[Path], result: DimensionResult) -> list[sarif.Finding]:
        findings: list[sarif.Finding] = []
        hashes: dict[str, str] = {}
        for report, label in _labels(reports).items():
            if not report.is_file():
                result.incomplete.append(f"SARIF report {label} is missing")
                continue
            hashes[label] = hashlib.sha256(report.read_bytes()).hexdigest()
            try:
                findings += sarif.load(report)
            except (ValueError, TypeError, AttributeError) as exc:
                result.incomplete.append(f"SARIF report {label} can't be read: {exc}")
        result.extra["sarif_sha256"] = hashes
        result.extra["tools"] = sorted({f.tool for f in findings})
        return findings

    def _count(self, ctx: Context, spec: Spec, findings: list[sarif.Finding],
               result: DimensionResult) -> dict[str, int]:  # fmt: skip
        """New findings per severity; each becomes an item. The rest are pre-existing."""
        counted = dict.fromkeys(SEVERITIES, 0)
        changed = sorted(ctx.changed)
        old = 0
        for f in sorted(findings, key=lambda f: (f.path, f.start, f.rule, f.message)):
            path = sarif.match_path(f.path, changed)
            added = ctx.line_changes(path)[0] if path else set()
            if path is None or not added.intersection(range(f.start, f.end + 1)):
                old += 1
                continue
            severity = self._severity(spec, f)
            counted[severity] += 1
            result.items.append(Item(signal=severity, path=path, line=f.start,
                                     message=f"{f.tool} {f.rule}: {f.message}"))  # fmt: skip
        result.extra["pre_existing"] = old
        return counted

    @staticmethod
    def _gate(spec: Spec, counted: dict[str, int], result: DimensionResult) -> None:
        blocking = [s for s in spec.params["block_severities"] if counted[s]]
        reviewing = [s for s in spec.params["review_severities"] if counted[s]]
        if blocking:
            result.gate = worst(result.gate, "block")
            result.reasons.append(f"new {' and '.join(blocking)} security findings")
        elif reviewing:
            result.gate = worst(result.gate, "review")
            result.reasons.append(f"new {' and '.join(reviewing)} security findings")

    @staticmethod
    def _severity(spec: Spec, f: sarif.Finding) -> str:
        if f.security_severity is not None:
            for name in ("critical", "high", "medium"):
                if f.security_severity >= float(spec.params["severity_thresholds"][name]):
                    return name
            return "low"
        return str(spec.params["level_severity"].get(f.level, "medium"))
