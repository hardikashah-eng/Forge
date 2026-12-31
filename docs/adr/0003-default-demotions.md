# ADR 0003: Dimensions that don't beat PR size stop gating by default

- Status: **proposed** (accepted when the PR that adds it merges)
- Date: 2026-12-31
- Evidence: [the first proof report](../proof/2026-12-20.md) and its [verdicts](../proof/2026-12-20-dimension-verdicts.json)
- Related: [#262](https://github.com/hardikashah-eng/Forge/pull/262) (the same demotion in Forge's own policy), [demotion.md](../demotion.md), [default-gates.md](../default-gates.md)

## Context

The December 20 proof replay scored 1,177 merged PRs from 11 public repositories (weighted to
stand for 23,400) exactly as the gate would have. No dimension's score beat "flag the largest PRs":
lifts ranged from −0.058 (Reusability) to −0.154 (Risk, AUC 0.453, below chance), and
Maintainability had too few positives (25) to judge. Forge's reviews caught 48.6% of reverted
PRs while flagging 48.9% of all PRs; flagging the same number of largest PRs caught 66.4%.

Demotion already exists as a policy setting, but `docs/demotion.md` said no dimension would be
demoted by default "until a report is published". The report is published. A new user who
installs Forge today still gets REVIEW verdicts from scores that predict worse than PR size,
which costs reviewer time and trust on day one.

## Decision

1. Without a policy setting, **Risk, Complexity, Maintainability, Readability, Reusability and
   Scope are informational**: scored, explained and posted, never gating. The scorecard says
   "informational by default" and what the gate would have been.
2. **Structure's score stops gating, its rule doesn't**: a new import cycle still blocks
   (`gate_on_score: false` by default). A cycle is a fact about the import graph, not a
   prediction.
3. **Breaks gates as before.** It already gates only on its rule (a removed or changed public
   function that has callers, unless declared); its 0–100 severity never gated.
4. **Compliance (with test integrity and test bypass) and Security gate as before** and can't be
   demoted: they gate on evidence (failed checks, weakened tests, scanner findings).
5. **The policy always wins.** `dimensions.<id>.informational: false` restores one dimension,
   `gate_on_score: true` restores Structure's thresholds, and `gate.default_demotions: false`
   restores every gate in one line. `gate.require_risk_profile: true` keeps Risk gating.
6. The defaults are a table in code (`policy.DEFAULT_INFORMATIONAL`, `DEFAULT_RULES_ONLY`), tied
   to the report by a test. A later report changes the table in a reviewed PR; `forge
   propose-demotions` writes explicit settings for teams that want to pin their own.

## Consequences

- New users are held only by deterministic checks: Compliance (tests, lint, types, format,
  test integrity, test bypass, gate tampering), Breaks, Security and new import cycles.
- Every scorecard fingerprint changes once (the policy gained `default_demotions`, and
  demoted results carry new fields). Recorded verdicts from before the upgrade won't match.
- **Existing users change behaviour on upgrade** unless they set `default_demotions: false`.
  This is the hard-to-reverse part: teams may build habits around fewer REVIEW verdicts.
- `forge propose-demotions` now writes `informational: false` for a dimension that earns its gate
  back, since the default no longer means "gating".
- An onboarded agent's risk budget still reads the Risk score; auto-approval and budgets are
  unaffected.

## Alternatives considered

| Option | For | Against |
|---|---|---|
| Keep defaults gating; document `propose-demotions` (status quo) | No behaviour change on upgrade | Every new user meets the weak scores first; the report's finding stays a footnote |
| Demote everything the report marked informational, Breaks and Structure included | Simplest to state | Switches off two deterministic rules the replay never measured (undeclared breaks, new cycles) |
| **Demote the six; Structure rules-only; Breaks unchanged** (chosen) | Keeps every deterministic check; removes only predictions that lost to size | Two kinds of demotion to explain |
| Ship a "Lite" mode only, leave full mode unchanged | No change for existing users | Full mode keeps gating on predictions shown not to work |

## Assumptions and limits

- The replay measured scores against reverts and regression fixes (L1 + L2) in 11 open-source
  repositories. A team's own repositories, or a different outcome (review rework, incidents),
  could rank the dimensions differently.
- The replay left out Compliance and Security (they need each repo's toolchain and evidence),
  so their value as gates rests on their being evidence, not on a measured lift.
- Breaks' and Structure's rules weren't measured separately from their scores. Keeping them is
  a judgement that a deterministic contract violation is worth a human look whatever its
  predictive power.
