"""Change sets: PRs in several repos that make up one change, scored and gated together.

See the locked spec spec/changeset/changeset.v1.md.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from fractions import Fraction
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator

from forge import __version__, numstat, scorecard
from forge import spec as spec_mod
from forge.dimensions import Direction, round_half_up, threshold_gate, worst
from forge.mdtable import cell
from forge.policy import GateLevel
from forge.scorecard import Scorecard

SPEC_FILE = "changeset/changeset.v1.md"
SPEC_SHA256 = "cc161a4e5c1b1f64662ba2568775a9e168cda205648829c79e2946667879bd81"


class Member(BaseModel):
    name: str
    repo: Path
    base: str
    head: str = "HEAD"
    policy_ref: str | None = None
    repository: str | None = None  # owner/repo, to post the result
    pr: int | None = None
    gitlab_project: str | None = None  # group/project, for a GitLab merge request
    mr: int | None = None  # the merge request's iid
    merge_after: list[str] = Field(default_factory=list)  # members to merge before this one


class Manifest(BaseModel):
    link: str
    members: list[Member]

    @model_validator(mode="after")
    def _unique_names(self) -> Manifest:
        """Each member's name keys its scores, reasons and linked-merge state, so a name
        used twice would show one member's results as the other's."""
        names = [m.name for m in self.members]
        repeated = sorted({n for n in names if names.count(n) > 1})
        if repeated:
            raise ValueError(f"member names must be unique; repeated: {', '.join(repeated)}")
        return self


class MemberResult(BaseModel):
    member: Member
    changed_lines: int
    scorecard: Scorecard


class AggregatedDimension(BaseModel):
    id: str
    title: str
    direction: Direction
    method: str
    score: int | None
    gate: GateLevel
    member_scores: dict[str, int | None] = Field(default_factory=dict)
    reasons: list[str] = Field(default_factory=list)


class Changeset(BaseModel):
    forge_version: str = __version__
    link: str
    gate: GateLevel
    members: list[MemberResult]
    dimensions: list[AggregatedDimension]
    spec_sha256: str
    fingerprint: str


def load_manifest(path: Path) -> Manifest:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    manifest = Manifest.model_validate(data)
    for member in manifest.members:
        if not member.repo.is_absolute():
            member.repo = (path.parent / member.repo).resolve()
    return manifest


def _changed_lines(member: Member, card: Scorecard) -> int:
    out = subprocess.run(
        ["git", "-C", str(member.repo), *numstat.diff_args(card.base, card.head, renames=True)],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    return sum(change.lines for change in numstat.parse(out))


def _aggregate(
    method: str,
    scored: list[tuple[MemberResult, int]],
    max_criticality: dict[str, float],
    params: dict[str, object],
) -> int | None:
    if not scored:
        return None
    values = [Fraction(s) for _, s in scored]
    if method == "min":
        return int(min(values))
    if method == "max":
        return int(max(values))
    if method == "sum":
        return min(100, int(sum(values)))
    if method == "max_plus_critical":
        best_member, best = max(scored, key=lambda pair: (pair[1], pair[0].member.name))
        threshold = float(str(params["critical_repo_threshold"]))
        bonus = int(str(params["critical_repo_bonus"]))
        extra = sum(
            1
            for result, _ in scored
            if result is not best_member
            and max_criticality.get(result.member.name, 0.0) >= threshold
        )
        return min(100, best + bonus * extra)
    # weighted_mean, union (v1) and anything unknown
    weights = [Fraction(max(result.changed_lines, 1)) for result, _ in scored]
    total = sum((w * v for w, v in zip(weights, values, strict=True)), Fraction(0))
    return round_half_up(total / sum(weights, Fraction(0)))


def score_changeset(manifest: Manifest) -> Changeset:
    spec = spec_mod.load(SPEC_FILE, SPEC_SHA256)
    members: list[MemberResult] = []
    for member in manifest.members:
        card = scorecard.score(member.repo, member.base, member.head, policy_ref=member.policy_ref)
        members.append(
            MemberResult(member=member, changed_lines=_changed_lines(member, card), scorecard=card)
        )

    ids: list[str] = []
    for result in members:
        for d in result.scorecard.dimensions:
            if d.id not in ids:
                ids.append(d.id)

    dimensions: list[AggregatedDimension] = []
    for dim_id in ids:
        present = [(r, d) for r in members for d in r.scorecard.dimensions if d.id == dim_id]
        sample = present[0][1]
        first = present[0][0]
        declared = scorecard.declared(first.member.repo, first.scorecard.policy_revision, sample)
        method = str(declared.get("aggregate") or spec.params["default_method"])
        scored = [(r, d.score) for r, d in present if d.score is not None]
        max_c = {r.member.name: float(d.extra.get("max_criticality", 0.0)) for r, d in present}
        value = _aggregate(method, scored, max_c, spec.params)
        gates = dict(declared.get("gates") or {})
        if all(d.extra.get("informational") for _, d in present):
            gates = {}  # every repo's policy demoted it, so the set's total can't gate either
        level, why = threshold_gate(value, sample.direction, gates)
        member_gate = worst("pass", *(d.gate for _, d in present))
        agg = AggregatedDimension(
            id=dim_id,
            title=sample.title,
            direction=sample.direction,
            method=method,
            score=value,
            gate=worst(level, member_gate),
            member_scores={r.member.name: d.score for r, d in present},
        )
        if why:
            agg.reasons.append(f"change set {why}")
        if len({d.spec_sha256 for _, d in present}) > 1:
            agg.reasons.append(f"members define it differently; aggregated with "
                               f"{first.member.name}'s definition")  # fmt: skip
        agg.reasons += [f"{r.member.name}: {d.gate}" for r, d in present if d.gate != "pass"]
        dimensions.append(agg)

    gate = worst("pass", *(d.gate for d in dimensions))
    payload = {
        "link": manifest.link,
        "spec": spec.sha256,
        "members": [[m.member.name, m.scorecard.fingerprint, m.changed_lines] for m in members],
        "dimensions": [d.model_dump(mode="json") for d in dimensions],
        "gate": gate,
    }
    fingerprint = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return Changeset(
        link=manifest.link,
        gate=gate,
        members=members,
        dimensions=dimensions,
        spec_sha256=spec.sha256,
        fingerprint=fingerprint,
    )


def markdown(cs: Changeset) -> str:
    labels = {"pass": "✅ PASS", "review": "⚠️ REVIEW", "block": "⛔ BLOCK"}
    names = [m.member.name for m in cs.members]
    lines = [
        f"## Forge change set `{cs.link}` · {labels[cs.gate]}",
        "",
        f"{len(names)} linked PRs are scored and gated **together**: none of them should "
        "merge unless the whole set passes.",
        "",
        "| Dimension | Change set | How | " + " | ".join(cell(n) for n in names) + " | Gate |",
        "|---|---|---|" + "---|" * len(names) + "---|",
    ]
    for d in cs.dimensions:
        cells = [
            "n/a" if d.member_scores.get(n) is None else str(d.member_scores[n]) for n in names
        ]
        score = "n/a" if d.score is None else str(d.score)
        lines.append(
            f"| {d.title} | **{score}** | {d.method} | "
            + " | ".join(cells)
            + f" | {labels[d.gate]} |"
        )
    reasons = [f"- {d.title}: {r}" for d in cs.dimensions for r in d.reasons]
    if reasons:
        lines += ["", *reasons]
    lines += ["", "| Member | Repo | Changed lines | PR scorecard |", "|---|---|---|---|"]
    for m in cs.members:
        where = (
            f"{m.member.repository}#{m.member.pr}"
            if m.member.repository and m.member.pr
            else m.member.repo.name
        )
        lines.append(
            f"| {cell(m.member.name)} | {cell(where)} | {m.changed_lines} "
            f"| {labels[m.scorecard.gate]} `{m.scorecard.fingerprint[:12]}` |"
        )
    lines += [
        "",
        f"<sub>Aggregation: `spec/{SPEC_FILE}` (sha256 `{cs.spec_sha256[:12]}`), locked · "
        f"forge {cs.forge_version} · fingerprint `{cs.fingerprint[:16]}`</sub>",
    ]
    return "\n".join(lines) + "\n"
