# Security baseline: SARIF findings new in a PR, and the commit each report scanned

Status: **built**. December 21, 2026. Evidence-gap work on the Security dimension (roadmap step 5, "Evidence adapters"), not a backlog row.

Nothing here changes a locked spec. The comparison is shown on the scorecard and from its own command; it is never scored, never gated and never in the scorecard's fingerprint.

User docs: [../sarif-baseline.md](../sarif-baseline.md).

## Problem

Security v1 counts a SARIF result when its first location overlaps a line the PR added or modified at the head. One report is enough, which keeps the rule simple and deterministic, but the line is a proxy for "the PR introduced this":

- A taint-tracking scanner (CodeQL, Semgrep Pro) reports at the **sink**. A PR that sends new input into an old `os.system` call gets a finding on a line it never touched, and Security calls it pre-existing.
- A dependency scanner reports against the manifest or lockfile line, which a transitive change can leave untouched.
- A PR that re-indents or edits a line with an old finding gets charged for it.

Separately, Security trusts whatever report it is handed. The spec says the report must come from a trusted job, but nothing checks that the report is a scan of **this** head: a stale report from an earlier push looks the same.

## Item and goal

| | |
|---|---|
| Item | Security-score evidence gaps (brief option b): new-vs-base findings, and whether the SARIF matches the head commit |
| Why not FRG-14 | The org profile registry would give every repo a reviewed risk profile. Without one, Risk is capped below its review threshold and "isn't enforced" (`dimensions/risk.py`); with one, it starts gating. The December 20 policy keeps only Compliance and Security gating, so FRG-14 would make a non-gating score gate |
| Goal | Strengthen the evidence behind one of the two scores that still gate, without changing how it scores |

## Goals and non-goals

Goals:

- For a PR, list findings that are new by baseline but sit off the added lines, and findings on added lines that were already on the base.
- Check the commit each report says it scanned against the commit it is meant to be.
- Flag scanners that ran on one side only or at different versions.
- Deterministic: the same revisions and report files always give the same output.
- No new dependency, no network, no scanner run; standalone modules only.

Non-goals:

- Changing Security's score, gate or fingerprint, or editing `spec/scoring/security.v1.md`.
- Running the base scan. The trusted gate job does that; wiring a pinned scanner into `forge-gate.yml` is still the next slice of roadmap step 5.
- Proving who produced a report (signatures, attestations).

## Design

```mermaid
flowchart LR
    BS[base SARIF<br/>trusted job, merge base] --> L[load: results,<br/>fingerprints, revisionId, tool versions]
    HS[head SARIF<br/>trusted job, head] --> L
    G[git diff base..head<br/>-M and --no-renames] --> M
    L --> M[match: fingerprint,<br/>then line through diff,<br/>then message]
    M --> C[classify against<br/>Security's added-line rule]
    L --> W[warnings: revision,<br/>one-sided tools, versions]
    C --> O[Markdown / JSON]
    W --> O
    O -.never.-> S[Security score, gate, fingerprint]
```

- `forge/sarifbase.py` reads each report with the same parsing as Security (`sarif._finding`, `sarif._rules`), so a result means the same thing in both. It also keeps each result's `partialFingerprints` and `fingerprints`, each run's `versionControlProvenance[].revisionId`, and each driver's name and version.
- `LineMap` runs two read-only diffs: `--no-renames` for Security's added lines (exactly what Security sees), and `-M` to move base lines to the head and follow renames.
- Matching needs the same tool, rule and file. Three passes, strongest first: every shared fingerprint key equal; the base line moved through the diff equals the head line; the same message. Both sides are sorted first and each base result is used once.
- Paths are normalized against each revision's file list, like `sarif.match_path`, so absolute paths from different runner workspaces still meet.
- `commands/sarif_baseline.py` adds `forge sarif-baseline` and `forge score --base-sarif`; the scorecard section comes through the `score_extras` hook, which is never part of the score. `mcp_tools/sarif_baseline.py` adds the MCP tool.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Score Security by baseline (security.v2) | A locked-spec change; needs the proof replay to show it does better than v1 and than flagging the largest PRs |
| Fail Security closed on a revision mismatch | Changes Security's gate, so also a spec change. Offered as `--require-revision` on the separate command instead |
| Match on fingerprints only | Semgrep OSS and many scanners write none; location and message passes cover them |
| Run the base scan inside Forge | Forge never runs scanners; trust and pinning belong to the gate job |
| Add fields to `sarif.Finding` | Edits a shared file Security depends on; a separate reader avoids a shared-file PR |

## Testing

`tests/test_sarif_baseline.py`:

- A fixture PR that shifts lines, edits one line and adds another: an old finding moved by the diff matches by location, an old finding on an edited line matches by message and is listed as counted by Security, a new finding on an untouched line is listed as missed, a removed file's finding is fixed.
- Fingerprints win over location, and a shared weak key (a column) alone doesn't match.
- Revision states `match` (including a 7-character abbreviation), `mismatch` and `not-stated`; one-sided tools aren't called new; version differences are warned about.
- A renamed file with absolute paths from two different roots.
- Line moving through insertions, replacements and deletions.
- Unreadable and missing reports raise; CLI exit codes 0, 1 and 2; JSON output.
- `forge score --base-sarif` adds the section while Security's result and the fingerprint stay identical.

## Risks

- **False confidence from a bad base scan.** Different rules or versions make PR-unrelated differences look new. Mitigated by the version and one-sided-tool warnings; the doc says the base scan must come from the same job.
- **Heuristic matching.** Without fingerprints, an edited line with a changed message shows as new plus fixed. Shown only, so the cost is a reviewer's attention, not a wrong gate.
- **Private helpers.** `sarif._finding` and `sarif._rules` are reused so both readers agree; a change there changes both, which is the intent.
- **Path quoting.** `core.quotePath=false` covers non-ASCII paths; a path with a tab or newline is still quoted by git and won't map.

## Trade-offs and assumptions

- **Shown, not scored (default).** Reversible: removing the section changes no score. Scoring by baseline waits for a new spec and proof.
- **Base means the merge base**, as Security diffs against it. `--no-merge-base` compares with the target tip instead.
- **A stated revision is a claim, not proof.** It catches stale and mixed-up reports, not a forger who writes the right SHA. Signed attestations are a follow-up.
- **`--require-revision` is off by default** because many scanners don't write `versionControlProvenance`; turning it on by default would fail most existing setups.
- **An abbreviated revision of 7 or more characters counts as a match.**

## Follow-ups

- Run the comparison on the proof replay's PRs to measure how often the line rule misses or over-counts; if it matters, propose `security.v2` with the baseline rule.
- Wire a pinned scanner job into `forge-gate.yml` that scans both the merge base and the head and passes both to the score job (roadmap step 5).
- Verify signed provenance (for example a GitHub artifact attestation) for SARIF artifacts, so the trusted job, not only the commit, is checked.
- Cache the base scan per merge base, since every PR on the same base needs the same one.
