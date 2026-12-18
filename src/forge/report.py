"""Render a Compliance verdict as Markdown for PR comments and CI summaries."""

from __future__ import annotations

from forge.compliance import Verdict

_GATE_LABEL = {"pass": "✅ PASS", "review": "⚠️ REVIEW", "block": "⛔ BLOCK"}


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
            "| Language | Score | New findings | Penalty | Already at base | Checks run |",
            "|---|---|---|---|---|---|",
        ]
    for r in verdict.languages:
        lang_score = "n/a" if r.score is None else str(r.score)
        checks = ", ".join(r.checks_run) or "—"
        lines.append(
            f"| {r.language} | {lang_score} | {len(r.new)} | −{r.penalty_total} "
            f"| {r.preexisting} | {checks} |"
        )
    for r in verdict.languages:
        if r.new:
            lines += ["", f"### New {r.language} findings", ""]
            lines += ["| Points | Kind | Where | Code | Message |", "|---|---|---|---|---|"]
            for s in r.new:
                f = s.finding
                where = f"`{f.path}:{f.line}`" if f.line else f"`{f.path}`"
                code = f"{f.code} ({f.rule_id})" if f.rule_id else f.code
                message = f.message.replace("|", "\\|")
                lines.append(f"| −{s.penalty} | {f.kind} | {where} | `{code}` | {message} |")
        notes = (
            r.problems
            + [f"not run in this version: {c}" for c in r.checks_not_supported]
            + [f"toolchain differs from pin: {m}" for m in r.toolchain_mismatch]
        )
        if notes:
            lines += ["", f"<sub>{r.language}: " + "; ".join(notes) + "</sub>"]
    lines += [
        "",
        "<sub>Forge 0.1 scores the Compliance dimension; the other scorecard dimensions "
        "(risk, breaks, maintainability, …) arrive in later versions. "
        "This comment updates on every push.</sub>",
        "",
        f"<sub>base `{verdict.base[:12]}` · head `{verdict.head[:12]}` · "
        f"forge {verdict.forge_version} · fingerprint `{verdict.fingerprint[:16]}`</sub>",
    ]
    return "\n".join(lines) + "\n"
