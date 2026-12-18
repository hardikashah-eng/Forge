"""The Compliance dimension: new lint, type and format failures cost points, per language.

Score per language = max(0, 100 - sum of penalties for findings the PR introduces).
The PR's Compliance score is the lowest language score. See docs/compliance.md.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from forge import __version__, gitutil
from forge import standards as std_mod
from forge.findings import Finding, split_new
from forge.runners import get_runner
from forge.standards import Standards

Gate = Literal["pass", "review", "block"]
LanguageStatus = Literal["scored", "n/a", "not-supported"]

DEFAULT_PENALTIES: dict[str, int] = {
    "build_failure": 100,
    "test_failure": 25,
    "flaky_test": 5,
    "type_error": 10,
    "rule_block": 40,
    "rule_error": 10,
    "lint_error": 5,
    "rule_warning": 3,
    "lint_warning": 1,
    "rule_info": 0,
    "format_violation": 1,
}
DEFAULT_REVIEW_BELOW = 80
_GATE_ORDER: dict[Gate, int] = {"pass": 0, "review": 1, "block": 2}


class ScoredFinding(BaseModel):
    finding: Finding
    penalty_key: str
    penalty: int


class LanguageResult(BaseModel):
    language: str
    status: LanguageStatus
    score: int | None = None
    files: list[str] = Field(default_factory=list)
    new: list[ScoredFinding] = Field(default_factory=list)
    preexisting: int = 0
    penalty_total: int = 0
    blocking_rules: list[str] = Field(default_factory=list)
    checks_run: list[str] = Field(default_factory=list)
    checks_not_supported: list[str] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list)
    tool_versions: dict[str, str] = Field(default_factory=dict)
    toolchain_mismatch: list[str] = Field(default_factory=list)


class Verdict(BaseModel):
    dimension: Literal["compliance"] = "compliance"
    forge_version: str = __version__
    base: str
    head: str
    score: int | None
    gate: Gate
    reasons: list[str]
    languages: list[LanguageResult]
    standards_sources: dict[str, str]
    fingerprint: str


def _classify(finding: Finding, standards: Standards) -> Finding:
    """Attach the standards rule a lint or type finding belongs to, if any."""
    for rule in standards.active_rules():
        if finding.code in rule.codes_for(finding.tool) and rule.applies_to(finding.path):
            return finding.model_copy(
                update={"kind": "rule", "rule_id": rule.id, "severity": rule.severity}
            )
    return finding


def _penalty_key(finding: Finding) -> str:
    if finding.kind == "rule":
        return f"rule_{finding.severity}"
    if finding.kind == "type":
        return "type_error"
    if finding.kind == "format":
        return "format_violation"
    return "lint_error"


def _language_of(path: str, loaded: dict[str, Standards]) -> str | None:
    for language in sorted(loaded):
        if loaded[language].covers(path):
            return language
    return None


def check(
    repo: Path,
    base: str,
    head: str = "HEAD",
    review_below: int = DEFAULT_REVIEW_BELOW,
    use_merge_base: bool = True,
) -> Verdict:
    """Score the Compliance dimension for the change from ``base`` to ``head``."""
    repo = repo.resolve()
    head_sha = gitutil.resolve(repo, head)
    base_sha = gitutil.resolve(repo, base)
    if use_merge_base:
        base_sha = gitutil.merge_base(repo, base_sha, head_sha)

    with tempfile.TemporaryDirectory(prefix="forge-") as tmp:
        tmp_path = Path(tmp)
        head_tree = gitutil.export_tree(repo, head_sha, tmp_path / "head")
        base_tree = gitutil.export_tree(repo, base_sha, tmp_path / "base")

        # Standards come from the base revision, so a PR can't relax the rules it is judged by.
        loaded: dict[str, Standards] = {}
        sources: dict[str, dict[str, str]] = {}
        for language in std_mod.available_languages():
            result = std_mod.load(language, base_tree)
            loaded[language] = result.standards
            sources[language] = result.sources

        by_language: dict[str, list[str]] = {}
        for path in gitutil.changed_files(repo, base_sha, head_sha):
            file_language = _language_of(path, loaded)
            if file_language is not None:
                by_language.setdefault(file_language, []).append(path)

        results = [
            _score_language(
                language,
                files,
                loaded[language],
                repo,
                base_sha,
                base_tree,
                head_tree,
                tmp_path / f"work-{language}",
            )
            for language, files in sorted(by_language.items())
        ]

    used_sources = {k: v for r in results for k, v in sources[r.language].items()}
    return _verdict(base_sha, head_sha, results, used_sources, review_below)


def _score_language(
    language: str,
    files: list[str],
    standards: Standards,
    repo: Path,
    base_sha: str,
    base_tree: Path,
    head_tree: Path,
    work: Path,
) -> LanguageResult:
    runner = get_runner(language)
    out = LanguageResult(language=language, status="scored", files=files)
    if runner is None:
        out.status = "not-supported"
        out.problems.append(f"no {language} runner in Forge {__version__} yet; not scored")
        return out

    base_files = [f for f in files if gitutil.exists_at(repo, base_sha, f)]
    head_run = runner.run(head_tree, files, standards, work / "head")
    base_run = runner.run(base_tree, base_files, standards, work / "base")

    out.checks_run = head_run.checks_run
    out.checks_not_supported = head_run.checks_not_supported
    out.tool_versions = head_run.tool_versions
    for tool, version in sorted(head_run.tool_versions.items()):
        pinned = standards.toolchain.get(tool)
        if pinned is not None and pinned != version:
            out.toolchain_mismatch.append(f"{tool} {version} (standards pin {pinned})")

    failed = {**base_run.checks_failed_to_run, **head_run.checks_failed_to_run}
    if failed:
        out.status = "n/a"
        out.problems += [f"{name} could not run: {why}" for name, why in sorted(failed.items())]
        return out

    head_findings = [_classify(f, standards) for f in head_run.findings]
    base_findings = [_classify(f, standards) for f in base_run.findings]
    new, existing = split_new(base_findings, head_findings)

    penalties = {**DEFAULT_PENALTIES, **standards.penalties}
    for finding in new:
        key = _penalty_key(finding)
        points = penalties.get(key, 0)
        out.new.append(ScoredFinding(finding=finding, penalty_key=key, penalty=points))
        if key == "rule_block" and finding.rule_id:
            out.blocking_rules.append(finding.rule_id)
    out.preexisting = len(existing)
    out.penalty_total = sum(s.penalty for s in out.new)
    out.score = max(0, 100 - out.penalty_total)
    return out


def _verdict(
    base_sha: str,
    head_sha: str,
    results: list[LanguageResult],
    sources: dict[str, str],
    review_below: int,
) -> Verdict:
    gate: Gate = "pass"
    reasons: list[str] = []

    def raise_gate(level: Gate, reason: str) -> None:
        nonlocal gate
        if _GATE_ORDER[level] > _GATE_ORDER[gate]:
            gate = level
        reasons.append(reason)

    scores = [r.score for r in results if r.score is not None]
    score = min(scores) if scores else None
    for r in results:
        if r.blocking_rules:
            rules = ", ".join(sorted(set(r.blocking_rules)))
            raise_gate("block", f"{r.language}: blocking rule broken ({rules})")
        if r.status == "n/a":
            raise_gate("review", f"{r.language}: a required check could not run")
        if r.score is not None and r.score < review_below:
            raise_gate("review", f"{r.language}: compliance {r.score} is below {review_below}")
    if not reasons:
        reasons.append(
            "no new lint, type or format failures"
            if results
            else "no code files changed, so there is nothing to score"
        )

    payload = {
        "forge_version": __version__,
        "base": base_sha,
        "head": head_sha,
        "standards": sources,
        "results": [r.model_dump(mode="json") for r in results],
        "score": score,
        "gate": gate,
    }
    fingerprint = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return Verdict(
        base=base_sha,
        head=head_sha,
        score=score,
        gate=gate,
        reasons=reasons,
        languages=results,
        standards_sources=sources,
        fingerprint=fingerprint,
    )
