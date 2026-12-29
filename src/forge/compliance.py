"""The Compliance dimension: new lint, type, format and test-integrity failures cost points.

Per language::

    score = max(0, 100 - min(cosmetic, cap) - min(hygiene, cap) - defects)

and the PR's Compliance score is the lowest language score. Findings are weighed by tier
(defect, hygiene, cosmetic) so style noise can't drown out real problems, and anything
Forge could not verify (unscored language, wrong tool version, a check that failed to
run) is reported as incomplete evidence and gated by policy, never silently passed.

Trust rules:

- Standards and policy come from the **policy revision** (the tip of the target branch),
  never from the PR, so a PR can't relax the rules it is judged by.
- Findings are compared against the **merge base**, so only what the PR adds is charged.
- Check tools never import code from the PR's tree (see ``runners.python._tool``).

See docs/trust-model.md.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from forge import __version__, bypass, crosscheck, globs, linemap, lintignore, rulecheck, testrun
from forge.context import Context, open_context
from forge.findings import Finding, Tier, split_new
from forge.integrity import check_tests
from forge.policy import GateLevel, GatePolicy, Policy
from forge.runners import get_runner
from forge.runners.common import version_matches
from forge.standards import Standards
from forge.testrun import Evidence

Gate = GateLevel
LanguageStatus = Literal["scored", "incomplete", "not-supported"]

DEFAULT_PENALTIES: dict[str, int] = {
    "build_failure": 100,
    "test_failure": 25,
    "test_integrity": 20,
    "test_weakened": 10,
    "test_bypass": 40,
    "trivial_assertion": 10,
    "test_without_assertions": 10,
    "flaky_test": 5,
    "type_error": 10,
    "rule_block": 40,
    "rule_error": 10,
    "lint_error": 5,
    "rule_warning": 3,
    "lint_warning": 1,
    "rule_info": 0,
    "format_violation": 1,
    "dependency_gap": 0,
}
DEFAULT_REVIEW_BELOW = 80
_GATE_ORDER: dict[Gate, int] = {"pass": 0, "review": 1, "block": 2}
_CODE_SUFFIXES = (
    ".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".go", ".rs", ".ts", ".tsx", ".js", ".jsx",
    ".java", ".kt", ".swift", ".cs", ".rb", ".php", ".scala", ".m", ".mm", ".cu", ".sh",
)  # fmt: skip


class ScoredFinding(BaseModel):
    finding: Finding
    penalty_key: str
    penalty: int


class TierTotals(BaseModel):
    defect: int = 0
    hygiene: int = 0
    cosmetic: int = 0
    hygiene_capped: bool = False
    cosmetic_capped: bool = False
    integrity_capped: bool = False


class LanguageResult(BaseModel):
    language: str
    status: LanguageStatus
    score: int | None = None
    files: list[str] = Field(default_factory=list)
    new: list[ScoredFinding] = Field(default_factory=list)
    evidence_gaps: list[Finding] = Field(default_factory=list)
    preexisting: int = 0
    tiers: TierTotals = Field(default_factory=TierTotals)
    penalty_total: int = 0
    blocking_rules: list[str] = Field(default_factory=list)
    checks_run: list[str] = Field(default_factory=list)
    checks_not_supported: list[str] = Field(default_factory=list)
    check_errors: list[str] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list)
    tool_versions: dict[str, str] = Field(default_factory=dict)
    toolchain_mismatch: list[str] = Field(default_factory=list)
    checks_need_sandbox: list[str] = Field(default_factory=list)
    rules_not_enforced: list[str] = Field(default_factory=list)
    tests: dict[str, int] | None = None  # passed/failed/skipped at head, from test evidence
    test_isolation: str | None = None
    test_evidence_problems: list[str] = Field(default_factory=list)


class Verdict(BaseModel):
    dimension: Literal["compliance"] = "compliance"
    forge_version: str = __version__
    base: str
    head: str
    policy_revision: str
    score: int | None
    gate: Gate
    reasons: list[str]
    incomplete_evidence: list[str]
    languages: list[LanguageResult]
    test_bypass: list[ScoredFinding] = Field(default_factory=list)
    test_changes_declared: list[str] = Field(default_factory=list)
    standards_sources: dict[str, str]
    fingerprint: str


def _classify(finding: Finding, standards: Standards) -> Finding:
    """Attach the standards rule (if any) and the tier a finding belongs to."""
    for rule in standards.active_rules():
        if finding.code in rule.codes_for(finding.tool) and rule.applies_to(finding.path):
            rule_tier: Tier = "hygiene" if rule.severity in ("warning", "info") else "defect"
            return finding.model_copy(
                update={
                    "kind": "rule",
                    "rule_id": rule.id,
                    "severity": rule.severity,
                    "tier": rule_tier,
                }
            )
    tier: Tier
    if finding.kind == "format":
        tier = "cosmetic"
    elif finding.kind == "type":
        tier = standards.tiers.classify(finding.code, default="defect")
    elif finding.kind in ("integrity", "test"):
        tier = "defect"
    else:
        tier = standards.tiers.classify(finding.code, default="hygiene")
    return finding.model_copy(update={"tier": tier})


def _penalty_key(finding: Finding) -> str:
    if finding.tier == "evidence":
        return "dependency_gap"
    if finding.kind == "rule":
        return f"rule_{finding.severity}"
    if finding.kind == "test":
        return "test_failure"
    if finding.kind == "integrity":
        if finding.tool == "forge-bypass":
            return "test_bypass"
        return {
            "assertions-reduced": "test_weakened",
            "assertion-trivial": "trivial_assertion",
            "test-without-assertions": "test_without_assertions",
        }.get(finding.code, "test_integrity")
    if finding.kind == "type" and (finding.code == "compile-error" or finding.tool == "rustc"):
        return "build_failure"  # compiled languages: the code no longer builds
    return {"type": "type_error", "format": "format_violation"}.get(finding.kind, "lint_error")


def _language_of(path: str, loaded: dict[str, Standards]) -> str | None:
    for language in sorted(loaded):
        if loaded[language].covers(path):
            return language
    return None


def _looks_like_code(path: str) -> bool:
    return path.endswith(_CODE_SUFFIXES)


def check(
    repo: Path,
    base: str,
    head: str = "HEAD",
    policy_ref: str | None = None,
    review_below: int | None = None,
    use_merge_base: bool = True,
    allow_exec: bool = False,
    test_evidence: Evidence | None = None,
) -> Verdict:
    """Score Compliance for the change from ``base`` to ``head``.

    ``policy_ref`` is the trusted revision whose ``.forge/`` standards and policy apply.
    It defaults to ``base`` as given (the target branch tip), not the merge base.
    """
    with open_context(
        repo, base, head, policy_ref, review_below, use_merge_base, allow_exec, test_evidence
    ) as ctx:
        return check_in(ctx)


def check_in(ctx: Context) -> Verdict:
    """Score Compliance inside an already opened scoring context."""
    by_language: dict[str, list[str]] = {}
    deleted_by_language: dict[str, list[str]] = {}
    unscored: list[str] = []
    for path in ctx.changed:
        file_language = ctx.language_of(path)
        if file_language is not None:
            by_language.setdefault(file_language, []).append(path)
        elif _looks_like_code(path):
            unscored.append(path)
    for path in ctx.deleted:
        file_language = ctx.language_of(path)
        if file_language is not None:
            deleted_by_language.setdefault(file_language, []).append(path)
            by_language.setdefault(file_language, [])

    results = [
        _score_language(
            language,
            files,
            deleted_by_language.get(language, []),
            ctx.standards[language],
            ctx.policy,
            ctx.repo,
            ctx.compare_sha,
            (ctx.base_tree, ctx.head_tree),
            ctx.work / f"compliance-{language}",
            ctx.allow_exec,
            _evidence_for(ctx),
        )
        for language, files in sorted(by_language.items())
    ]
    bypass_found = [
        ScoredFinding(
            finding=f, penalty_key="test_bypass", penalty=DEFAULT_PENALTIES["test_bypass"]
        )
        for f in bypass.detect(ctx.base_tree, ctx.head_tree, ctx.changed, ctx.deleted)
    ]
    declared = ctx.trailers("Forge-Test-Change")
    used_sources = {k: v for r in results for k, v in ctx.standards_sources[r.language].items()}
    if ctx.policy_source:
        used_sources[".forge/policy.yaml"] = ctx.policy_source
    return _verdict(
        ctx.compare_sha,
        ctx.head_sha,
        ctx.policy_sha,
        results,
        unscored,
        used_sources,
        ctx.policy,
        (bypass_found, declared),
    )


def _score_language(
    language: str,
    files: list[str],
    deleted: list[str],
    standards: Standards,
    policy: Policy,
    repo: Path,
    base_sha: str,
    trees: tuple[Path, Path],
    work: Path,
    allow_exec: bool = False,
    evidence: Evidence | None = None,
) -> LanguageResult:
    base_tree, head_tree = trees
    runner = get_runner(language)
    out = LanguageResult(language=language, status="scored", files=files)
    if runner is None:
        out.status = "not-supported"
        out.problems.append(f"Forge {__version__} has no {language} runner yet")
        return out

    present = [f for f in files if (head_tree / f).is_file()]
    base_files = [f for f in files if (base_tree / f).is_file()]
    head_run = runner.run(head_tree, present, standards, work / "head", allow_exec)
    base_run = runner.run(base_tree, base_files, standards, work / "base", allow_exec)
    # Codes the repo's own linter deliberately allows, as its reviewed standards adopted.
    head_run.findings = lintignore.apply(head_run.findings, standards)
    base_run.findings = lintignore.apply(base_run.findings, standards)
    head_run.findings += rulecheck.check(head_tree, present, standards)
    base_run.findings += rulecheck.check(base_tree, base_files, standards)

    out.checks_run = head_run.checks_run
    out.checks_not_supported = head_run.checks_not_supported
    out.tool_versions = head_run.tool_versions
    out.checks_need_sandbox = sorted(set(head_run.checks_need_sandbox))
    out.rules_not_enforced = rulecheck.not_enforced(language, standards)
    for tool, version in sorted(head_run.tool_versions.items()):
        pinned = standards.toolchain.get(tool)
        if pinned is not None and not version_matches(str(pinned), version):
            out.toolchain_mismatch.append(f"{tool} {version} ran, standards pin {pinned}")

    failed = {**base_run.checks_failed_to_run, **head_run.checks_failed_to_run}
    out.check_errors = [f"{name}: {why}" for name, why in sorted(failed.items())]

    head_findings = [_classify(f, standards) for f in head_run.findings]
    base_findings = [_classify(f, standards) for f in base_run.findings]
    new, existing = split_new(base_findings, head_findings, linemap.build(base_tree, head_tree))

    # Rust keeps unit tests inline in source files; elsewhere only test files count.
    def is_test(path: str) -> bool:
        return (
            language == "rust"
            or not standards.tests.paths
            or (globs.match_any(path, standards.tests.paths))
        )

    integrity = check_tests(
        base_tree,
        head_tree,
        [f for f in files if is_test(f)],
        [f for f in deleted if is_test(f)],
    )
    new += [_classify(f, standards) for f in integrity]
    if evidence is not None:
        weakened = {testrun.normalize(f.snippet) for f in integrity}
        test_findings = _test_findings(language, evidence, out, weakened)
        new += [_classify(f, standards) for f in test_findings]
    elif policy.gate.require_test_evidence:
        out.test_evidence_problems.append("no trusted test evidence was supplied")

    out.evidence_gaps = [f for f in head_findings if f.tier == "evidence"]
    new = [f for f in new if f.tier != "evidence"]

    penalties = {**DEFAULT_PENALTIES, **standards.penalties}
    raw = {"defect": 0, "hygiene": 0, "cosmetic": 0}
    integrity_points = 0
    seen: dict[str, int] = {}
    ordered = sorted(new, key=lambda f: (f.path, f.line, f.code, f.message))
    for finding in ordered:
        key = _penalty_key(finding)
        points = penalties.get(key, 0)
        repeat_key = finding.rule_id or f"{finding.tool}:{finding.code}"
        seen[repeat_key] = seen.get(repeat_key, 0) + 1
        if seen[repeat_key] > policy.repeats.full:
            points = min(points, policy.repeats.then)
        out.new.append(ScoredFinding(finding=finding, penalty_key=key, penalty=points))
        if finding.kind == "integrity":
            integrity_points += points
        else:
            raw[finding.tier or "hygiene"] += points
        if key == "rule_block" and finding.rule_id:
            out.blocking_rules.append(finding.rule_id)

    caps = policy.caps
    out.tiers = TierTotals(
        defect=raw["defect"] + min(integrity_points, caps.integrity),
        hygiene=min(raw["hygiene"], caps.hygiene),
        cosmetic=min(raw["cosmetic"], caps.cosmetic),
        hygiene_capped=raw["hygiene"] > caps.hygiene,
        cosmetic_capped=raw["cosmetic"] > caps.cosmetic,
        integrity_capped=integrity_points > caps.integrity,
    )
    out.preexisting = len(existing)
    out.penalty_total = out.tiers.defect + out.tiers.hygiene + out.tiers.cosmetic
    out.score = max(0, 100 - out.penalty_total)
    if out.check_errors or out.toolchain_mismatch:
        out.status = "incomplete"
    return out


def _evidence_for(ctx: Context) -> Evidence | None:
    """The gate's test evidence, if it is for exactly this base and head."""
    ev = ctx.test_evidence
    if ev is None or (ev.head, ev.base) != (ctx.head_sha, ctx.compare_sha):
        return None
    return ev


def _test_findings(
    language: str, evidence: Evidence, out: LanguageResult, weakened: set[str]
) -> list[Finding]:
    """New test failures, and trusted tests that stopped running, from test evidence."""
    shard_errors = evidence.shard_errors()
    if shard_errors:
        out.check_errors.extend(f"tests: {error}" for error in shard_errors)
        return []
    base, head = evidence.runs_for(language)
    if head is None:
        out.test_evidence_problems.append("the test evidence has no run for this language")
        return []
    out.test_isolation = head.isolation
    if not head.ran:
        out.check_errors.append(f"tests: {head.error or 'did not run'}")
        return []
    out.tests = {o: sum(1 for r in head.results if r.outcome == o)
                 for o in ("passed", "failed", "skipped")}  # fmt: skip
    if base is None or not base.ran:
        out.test_evidence_problems.append(
            "tests didn't run at the merge base, so every failure is charged"
        )
    errors, notes = crosscheck.review(
        base.problems if base else [], head.problems, head.new_tests_not_run
    )
    out.check_errors += [f"tests: {e}" for e in errors]
    out.test_evidence_problems += notes
    base_results = base.results if base else []
    base_failed = {r.key for r in base_results if r.outcome == "failed"}  # scope and name
    base_ran = {r.name for r in base_results if r.outcome != "skipped"}
    newly = {r.name for r in head.results if r.outcome == "failed" and r.key not in base_failed}
    failed = sorted(newly)
    findings = [
        _failure(name, head.tool or "tests", name in base_ran, name in weakened,
                 name in head.edited_tests)
        for name in failed
    ]  # fmt: skip
    # A skip is not a run: a trusted test the PR's code now skips (importorskip, skipif on
    # something the PR changed) is a test that stopped running, like one with no result.
    head_names = {r.name for r in head.results}
    head_ran = {r.name for r in head.results if r.outcome != "skipped"}
    for name in sorted(base_ran - head_ran):
        how = "was skipped at the head" if name in head_names else "not at the head"
        findings.append(
            Finding(kind="integrity", tool="forge-tests", code="test-not-run", path="", line=0,
                    message=f"test {name} ran at the merge base but {how}",
                    snippet=name)
        )  # fmt: skip
    return findings


def _failure(name: str, tool: str, ran_at_base: bool, weakened: bool, edited: bool) -> Finding:
    """How a newly failing test counts (compliance.v2, "Test evidence").

    The failing test is the target branch's version. If the PR edited it, the PR changed
    what it expects: a human confirms that (review), unless the PR's edit also weakened
    the test, which is a weaker test hiding a broken change (a test failure, block).
    """
    if edited and not weakened:
        return Finding(kind="integrity", tool="forge-tests", code="test-expectation-changed",
                       path="", line=0, snippet=name,
                       message=f"the target branch's version of {name} fails; this PR edited "
                       "that test, so confirm the new expectation")  # fmt: skip
    if weakened:
        message = f"the target branch's version of {name} fails, and this PR weakened that test"
    elif ran_at_base:
        message = f"test {name} fails (it passes at the merge base)"
    else:
        message = f"new test {name} fails"
    return Finding(kind="test", tool=tool, code="test-failed", path="", line=0,
                   message=message, snippet=name)  # fmt: skip


class _Gate:
    """The verdict being built: the strictest gate level reached, and why."""

    def __init__(self) -> None:
        self.level: Gate = "pass"
        self.reasons: list[str] = []
        self.incomplete: list[str] = []

    def raise_to(self, level: Gate, reason: str) -> None:
        if _GATE_ORDER[level] > _GATE_ORDER[self.level]:
            self.level = level
        if level != "pass":
            self.reasons.append(reason)

    def unverified(self, items: list[str], level: Gate, reason: str) -> None:
        """Record evidence Forge couldn't verify, and apply the policy's gate for it."""
        if items:
            self.incomplete += items
            self.raise_to(level, reason)


def _check_gates(r: LanguageResult, rules: GatePolicy, g: _Gate) -> None:
    """Gates from the static checks of one language."""
    lang = r.language
    if r.blocking_rules:
        g.raise_to(
            "block", f"{lang}: blocking rule broken ({', '.join(sorted(set(r.blocking_rules)))})"
        )
    integrity = [s for s in r.new if s.finding.kind == "integrity"]
    if integrity:
        g.raise_to(
            rules.on_test_integrity,
            f"{lang}: {len(integrity)} test(s) removed, skipped or weakened",
        )
    if r.score is not None and r.score < rules.review_below:
        g.raise_to("review", f"{lang}: compliance {r.score} is below {rules.review_below}")
    if r.status == "not-supported":
        g.unverified(
            [f"{lang}: {len(r.files)} changed file(s) not scored"],
            rules.on_unscored_language,
            f"{lang}: changed files were not scored",
        )
    g.unverified(
        [f"{lang}: check could not run ({p})" for p in r.check_errors],
        rules.on_check_error,
        f"{lang}: a required check could not run",
    )
    g.unverified(
        [f"{lang}: {m}" for m in r.toolchain_mismatch],
        rules.on_toolchain_mismatch,
        f"{lang}: tools differ from the pinned versions",
    )
    if r.evidence_gaps:
        g.unverified(
            [f"{lang}: {len(r.evidence_gaps)} import(s) the type checker can't see"],
            rules.on_dependency_gap,
            f"{lang}: dependencies missing for the type check",
        )
    if r.checks_need_sandbox:
        names = ", ".join(r.checks_need_sandbox)
        g.unverified(
            [f"{lang}: {names} need a sandbox run (--allow-exec)"],
            rules.on_sandbox_required,
            f"{lang}: {names} were not run outside a sandbox",
        )


def _test_gates(r: LanguageResult, rules: GatePolicy, g: _Gate) -> None:
    """Gates from the trusted test evidence of one language."""
    lang = r.language
    failing = [s for s in r.new if s.finding.kind == "test"]
    if failing:
        g.raise_to(rules.on_test_failure, f"{lang}: {len(failing)} test(s) fail")
    if r.test_isolation == "none":
        g.unverified(
            [f"{lang}: tests ran without isolation, so the results are untrusted"],
            rules.on_untrusted_test_evidence,
            f"{lang}: test evidence is not isolated",
        )
    missing = [p for p in r.test_evidence_problems if "no trusted test evidence" in p]
    g.incomplete += [f"{lang}: {p}" for p in r.test_evidence_problems if p not in missing]
    g.unverified(
        [f"{lang}: {p}" for p in missing],
        rules.on_missing_test_evidence,
        f"{lang}: no trusted test evidence",
    )


def _verdict(
    base_sha: str,
    head_sha: str,
    policy_sha: str,
    results: list[LanguageResult],
    unscored: list[str],
    sources: dict[str, str],
    policy: Policy,
    tests: tuple[list[ScoredFinding], list[str]] = ([], []),
) -> Verdict:
    g = _Gate()
    rules = policy.gate
    for r in results:
        _check_gates(r, rules, g)
        _test_gates(r, rules, g)
    bypassed, declared = tests
    bypass_points = min(sum(s.penalty for s in bypassed), policy.caps.integrity)
    if bypassed:
        what = f"{len(bypassed)} change(s) stop tests from running or from failing CI"
        if declared:
            g.raise_to("review", f"{what} (declared: {'; '.join(declared)})")
        else:
            g.raise_to(rules.on_test_bypass, f"{what}, with no Forge-Test-Change trailer")
    if unscored:
        g.unverified(
            [f"{len(unscored)} changed code file(s) in languages without standards"],
            rules.on_unscored_language,
            "changed code in a language Forge does not score",
        )
    gate, reasons, incomplete = g.level, g.reasons, g.incomplete

    scores = [r.score for r in results if r.score is not None]
    if bypassed:
        scores.append(100 - bypass_points)
    score = min(scores) if scores else None
    if not reasons:
        if results:
            reasons.append("no new defects, and nothing Forge could not verify")
        elif unscored:
            reasons.append("only unscored languages changed")
        else:
            reasons.append("no code files changed, so there is nothing to score")

    payload = {
        "forge_version": __version__,
        "base": base_sha,
        "head": head_sha,
        "policy_revision": policy_sha,
        "policy": policy.model_dump(mode="json"),
        "standards": sources,
        "results": [r.model_dump(mode="json") for r in results],
        "unscored": unscored,
        "test_bypass": [s.model_dump(mode="json") for s in bypassed],
        "test_changes_declared": declared,
        "score": score,
        "gate": gate,
    }
    fingerprint = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return Verdict(
        base=base_sha,
        head=head_sha,
        policy_revision=policy_sha,
        score=score,
        gate=gate,
        reasons=reasons,
        incomplete_evidence=incomplete,
        languages=results,
        test_bypass=bypassed,
        test_changes_declared=declared,
        standards_sources=sources,
        fingerprint=fingerprint,
    )
