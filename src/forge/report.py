"""Render a Compliance verdict as Markdown for PR comments and CI summaries.

Defects come first and in full; hygiene and cosmetic findings are folded away, so style
noise never hides the findings that matter.
"""

from __future__ import annotations

from pathlib import Path

from forge import sarif
from forge.callgraph import BlastRadius
from forge.compliance import LanguageResult, ScoredFinding, Verdict
from forge.dimensions import DimensionResult
from forge.scorecard import Scorecard, is_custom

_GATE_LABEL = {"pass": "✅ PASS", "review": "⚠️ REVIEW", "block": "⛔ BLOCK"}
_MAX_ROWS = 50


def _cell(text: str) -> str:
    """Text made safe for one Markdown table cell: a ``|`` ends a cell even inside backticks
    in GitHub's tables, and a line break ends the row."""
    return " ".join(text.splitlines()).replace("|", "\\|")


def _rows(findings: list[ScoredFinding]) -> list[str]:
    lines = ["| Points | Kind | Where | Code | Message |", "|---|---|---|---|---|"]
    for s in findings[:_MAX_ROWS]:
        f = s.finding
        where = f"`{_cell(f.path)}:{f.line}`" if f.line else f"`{_cell(f.path)}`"
        code = _cell(f"{f.code} ({f.rule_id})" if f.rule_id else f.code)
        lines.append(f"| −{s.penalty} | {f.kind} | {where} | `{code}` | {_cell(f.message)} |")
    if len(findings) > _MAX_ROWS:
        lines.append(f"| | | | | …and {len(findings) - _MAX_ROWS} more |")
    return lines


def _tier_cell(r: LanguageResult, tier: str) -> str:
    count = sum(1 for s in r.new if s.finding.tier == tier)
    points = getattr(r.tiers, tier)
    capped = " (capped)" if _tier_capped(r, tier) else ""
    return f"{count} · −{points}{capped}" if count else "—"


def _tier_capped(r: LanguageResult, tier: str) -> bool:
    """Whether a tier's points were capped. Defect points hold the test-integrity findings,
    whose total is capped too (``integrity_capped``); other defects never are."""
    if tier == "defect":
        return r.tiers.integrity_capped
    return bool(getattr(r.tiers, f"{tier}_capped", False))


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
        if r.rules_not_enforced:
            lines += ["", f"<sub>{r.language}: standards rules Forge can't enforce yet "
                      f"(review by hand): {', '.join(r.rules_not_enforced)}</sub>"]  # fmt: skip
    if verdict.test_bypass:
        declared = "; ".join(verdict.test_changes_declared)
        title = "### Tests switched off or bypassed"
        lines += ["", title + (f" (declared: {declared})" if declared else ""), ""]
        lines += _rows(verdict.test_bypass)
    lines += [
        "",
        "<sub>This comment updates on every push.</sub>",
        "",
        f"<sub>base `{verdict.base[:12]}` · head `{verdict.head[:12]}` · "
        f"policy `{verdict.policy_revision[:12]}` · forge {verdict.forge_version} · "
        f"fingerprint `{verdict.fingerprint[:16]}`</sub>",
    ]
    return "\n".join(lines) + "\n"


# ── full scorecard ──────────────────────────────────────────────────────────────────────

_BETTER = {"higher_is_better": "higher", "lower_is_better": "lower"}


def _fmt(value: float | None) -> str:
    """A number for a table cell: three significant figures, never scientific notation
    (``:.3g`` alone turns a size ratio of 1234.5 into ``1.23e+03``)."""
    if value is None:
        return "—"
    if float(value).is_integer():
        return str(int(value))
    short = f"{value:.3g}"
    if "e" not in short:
        return short
    mantissa, exponent = short.split("e")
    if int(exponent) > 0:  # 1000 or more: keep every whole digit, drop the fraction
        return f"{value:.0f}"
    decimals = len(mantissa.partition(".")[2]) - int(exponent)
    return f"{value:.{decimals}f}"


def explain_markdown(d: DimensionResult, heading: str = "###") -> str:
    """Why a dimension scored what it did: every signal's measurement and contribution."""
    score = "n/a" if d.score is None else str(d.score)
    lines = [
        f"{heading} {d.title}: {score} ({_BETTER[d.direction]} is better) · {_GATE_LABEL[d.gate]}",
        "",
    ]
    lines += [f"- {r}" for r in d.reasons]
    lines += [f"- incomplete: {i}" for i in d.incomplete]
    if d.signals:
        if d.id == "compliance":
            lines += ["", "| Signal | Count | Points lost |", "|---|---|---|"]
            for s in d.signals:
                capped = " (capped)" if s.detail == "capped" else ""
                lines.append(f"| {s.label} | {_fmt(s.raw)} | {_fmt(s.points)}{capped} |")
        else:
            verb = "earned" if d.direction == "higher_is_better" else "added"
            lines += [
                "",
                f"| Signal | Measured | Good | Bad | Weight | Normalized | Points {verb} |",
                "|---|---|---|---|---|---|---|",
            ]
            for s in d.signals:
                measured = "not measured" if s.raw is None else _fmt(s.raw)
                detail = f" ({s.detail})" if s.detail else ""
                lines.append(
                    f"| {s.label}{detail} | {measured} | {_fmt(s.good)} | {_fmt(s.bad)} "
                    f"| {_fmt(s.weight)} | {_fmt(s.normalized)} | {s.points:.1f} |"
                )
    if d.items:
        lines += ["", "| Signal | Where | What |", "|---|---|---|"]
        for item in d.items[:_MAX_ROWS]:
            where = f"`{_cell(item.path)}:{item.line}`" if item.line else f"`{_cell(item.path)}`"
            lines.append(f"| {item.signal} | {where} | {_cell(item.message)} |")
        if len(d.items) > _MAX_ROWS:
            lines.append(f"| | | …and {len(d.items) - _MAX_ROWS} more |")
    if d.spec_path:
        lines += ["", _defined_by(d)]
    return "\n".join(lines) + "\n"


def _defined_by(d: DimensionResult) -> str:
    """Where the formula lives: a built-in's locked spec, or a custom dimension's file."""
    version = f"v{d.spec_version}, sha256 `{d.spec_sha256[:12]}`"
    if is_custom(d.spec_path):
        return f"<sub>Defined in `{d.spec_path}` ({version}) in the policy revision.</sub>"
    return f"<sub>Formula: `spec/{d.spec_path}` ({version}), locked.</sub>"


def scorecard_markdown(card: Scorecard) -> str:
    lines = [
        f"## Forge scorecard · {_GATE_LABEL[card.gate]}",
        "",
        "| Dimension | Score | Better | Gate | Why |",
        "|---|---|---|---|---|",
    ]
    for d in card.dimensions:
        score = "n/a" if d.score is None else str(d.score)
        why = "; ".join(d.reasons[:2]) or ("partial: " + d.incomplete[0] if d.incomplete else "")
        lines.append(
            f"| {d.title} | {score} | {_BETTER[d.direction]} | {_GATE_LABEL[d.gate]} "
            f"| {_cell(why)} |"
        )
    for d in card.dimensions:
        lines += [
            "",
            f"<details><summary>{d.title}: how this score was calculated</summary>",
            "",
            explain_markdown(d, heading="####"),
            "</details>",
        ]
    if card.blast_radius is not None:
        lines += blast_radius_markdown(card.blast_radius)
    lines += [
        "",
        "<sub>Scores depend only on the two revisions, the target branch's policy and the "
        "locked specs, so every agent and every run gets the same result. "
        "This comment updates on every push.</sub>",
        "",
        f"<sub>base `{card.base[:12]}` · head `{card.head[:12]}` · "
        f"policy `{card.policy_revision[:12]}` · forge {card.forge_version} · "
        f"fingerprint `{card.fingerprint[:16]}`</sub>",
    ]
    return "\n".join(lines) + "\n"


def blast_radius_markdown(b: BlastRadius, limit: int = 15) -> list[str]:
    """The call-graph context of the change: shown for a reviewer, never scored."""
    if not b.units and not b.new_edges:
        return ["", f"<sub>Blast radius (not scored): {_cell(b.note)}.</sub>"] if b.note else []
    widest = b.widest
    head = f"{len(b.units)} unit(s) touched"
    if widest is not None:
        head += f"; widest reach {widest.reach} file(s), from `{_cell(widest.unit)}`"
    if b.new_edges:
        head += (
            f"; {len(b.new_edges)} new module dependenc{'y' if len(b.new_edges) == 1 else 'ies'}"
        )
    lines = ["", f"<details><summary>Blast radius (not scored, not in the fingerprint): {head}"
             "</summary>", "",
             "| Unit | Lines | Callers (files) | Reach (files) | Calls | Tests reaching |",
             "|---|---|---|---|---|---|"]  # fmt: skip
    ranked = sorted(b.units, key=lambda u: (-u.reach, -u.callers, -u.calls, u.path, u.unit))
    for u in ranked[:limit]:
        gone = " (removed)" if u.removed else ""
        lines.append(f"| `{_cell(u.path)}` `{_cell(u.unit)}`{gone} | {u.lines} | {u.callers} "
                     f"| {u.reach} | {u.calls} | {u.tests} |")  # fmt: skip
    if len(ranked) > limit:
        lines.append(f"| …and {len(ranked) - limit} more | | | | | |")
    if b.new_edges:
        lines += ["", "New module dependencies: " + ", ".join(f"`{e}`" for e in b.new_edges)]
    notes = [b.note] if b.note else []
    if b.ambiguous_calls:
        notes.append(f"{b.ambiguous_calls} method call(s) more than one class could answer "
                     "were left out")  # fmt: skip
    lines += ["", "<sub>Callers: other files using the unit directly. Reach: other files "
              "that reach it through any chain of calls or references. Calls: units it uses. "
              "Python only, resolved statically" + (f"; {'; '.join(notes)}" if notes else "")
              + ".</sub>", "", "</details>"]  # fmt: skip
    return lines


def advisory_markdown(reports: list[Path], limit: int = 30) -> str:
    """Findings from advisory reports (an LLM reviewer, an unpinned scanner): shown for a
    person to read, never scored, and not part of the fingerprint."""
    findings: list[sarif.Finding] = []
    problems: list[str] = []
    for path in reports:
        try:
            findings += sarif.load(path)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            problems.append(f"{path.name}: {exc}")
    lines = ["", "<details><summary>Advisory findings (not scored, not in the fingerprint): "
             f"{len(findings)}</summary>", "", "| Tool | Where | Rule | Finding |",
             "|---|---|---|---|"]  # fmt: skip
    for f in sorted(findings, key=lambda f: (f.path, f.start, f.rule))[:limit]:
        lines.append(f"| {_cell(f.tool)} | `{_cell(f.path)}:{f.start}` | {_cell(f.rule)} "
                     f"| {_cell(f.message)} |")  # fmt: skip
    if len(findings) > limit:
        lines.append(f"| | | | …and {len(findings) - limit} more |")
    lines += [f"- could not read {p}" for p in problems]
    lines += ["", "</details>", ""]
    return "\n".join(lines)
