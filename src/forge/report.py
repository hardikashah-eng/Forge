"""Render a Compliance verdict as Markdown for PR comments and CI summaries.

Defects come first and in full; hygiene and cosmetic findings are folded away, so style
noise never hides the findings that matter.
"""

from __future__ import annotations

from forge.compliance import LanguageResult, ScoredFinding, Verdict

_GATE_LABEL = {"pass": "✅ PASS", "review": "⚠️ REVIEW", "block": "⛔ BLOCK"}
_MAX_ROWS = 50


def _rows(findings: list[ScoredFinding]) -> list[str]:
    lines = ["| Points | Kind | Where | Code | Message |", "|---|---|---|---|---|"]
    for s in findings[:_MAX_ROWS]:
        f = s.finding
        where = f"`{f.path}:{f.line}`" if f.line else f"`{f.path}`"
        code = f"{f.code} ({f.rule_id})" if f.rule_id else f.code
        message = f.message.replace("|", "\\|")
        lines.append(f"| −{s.penalty} | {f.kind} | {where} | `{code}` | {message} |")
    if len(findings) > _MAX_ROWS:
        lines.append(f"| | | | | …and {len(findings) - _MAX_ROWS} more |")
    return lines


def _tier_cell(r: LanguageResult, tier: str) -> str:
    count = sum(1 for s in r.new if s.finding.tier == tier)
    points = getattr(r.tiers, tier)
    capped = " (capped)" if getattr(r.tiers, f"{tier}_capped", False) else ""
    return f"{count} · −{points}{capped}" if count else "—"


def markdown(verdict: Verdict) -> str:
    score = "n/a" if verdict.score is None else f"{verdict.score}/100"
    lines = [
        f"## Forge · Compliance {score} · {_GATE_LABEL[verdict.gate]}",
        "",
        *[f"- {reason}" for reason in verdict.reasons],
    ]
    if verdict.languages:
        lines += [
            "",
            "| Language | Score | Defects | Hygiene | Cosmetic | Already at base | Checks run |",
            "|---|---|---|---|---|---|---|",
        ]
        for r in verdict.languages:
            lang_score = "n/a" if r.score is None else str(r.score)
            lines.append(
                f"| {r.language} | {lang_score} | {_tier_cell(r, 'defect')} "
                f"| {_tier_cell(r, 'hygiene')} | {_tier_cell(r, 'cosmetic')} "
                f"| {r.preexisting} | {', '.join(r.checks_run) or '—'} |"
            )
    if verdict.incomplete_evidence:
        lines += ["", "**Incomplete evidence** (could not be verified):", ""]
        lines += [f"- {item}" for item in verdict.incomplete_evidence]
    for r in verdict.languages:
        defects = [s for s in r.new if s.finding.tier == "defect"]
        minor = [s for s in r.new if s.finding.tier in ("hygiene", "cosmetic")]
        if defects:
            lines += ["", f"### {r.language}: defects", "", *_rows(defects)]
        if minor:
            lines += [
                "",
                f"<details><summary>{r.language}: {len(minor)} hygiene and cosmetic "
                "findings</summary>",
                "",
                *_rows(minor),
                "",
                "</details>",
            ]
        if r.checks_not_supported:
            lines += ["", f"<sub>{r.language}: not run by this version: "
                      f"{', '.join(r.checks_not_supported)}</sub>"]  # fmt: skip
    lines += [
        "",
        "<sub>Forge 0.1 scores the Compliance dimension; the other scorecard dimensions "
        "(risk, breaks, maintainability, …) arrive in later versions. "
        "This comment updates on every push.</sub>",
        "",
        f"<sub>base `{verdict.base[:12]}` · head `{verdict.head[:12]}` · "
        f"policy `{verdict.policy_revision[:12]}` · forge {verdict.forge_version} · "
        f"fingerprint `{verdict.fingerprint[:16]}`</sub>",
    ]
    return "\n".join(lines) + "\n"
