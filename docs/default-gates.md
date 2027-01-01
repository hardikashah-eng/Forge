# What gates by default

Forge only holds a pull request on checks that are facts about the change. Scores that the
[first proof report](proof/2026-12-20.md) found no better than "flag the largest PRs" are still
scored, explained and posted, but they don't gate unless your policy says so
([ADR 0003](adr/0003-default-demotions.md)).

| Dimension | Default | What can hold a PR |
|---|---|---|
| Compliance | gates | new build, type, lint, format and test failures; test integrity (removed, skipped, weakened or assertion-free tests); test bypass and gate tampering |
| Security | gates | scanner findings from SARIF |
| Breaks | gates | a removed or changed public function that still has callers, unless declared with `Forge-Breaks:` (then REVIEW) |
| Structure | rules only | a new import cycle blocks; the 0–100 score and its `review_below` threshold don't gate |
| Risk, Complexity, Maintainability, Readability, Reusability, Scope | informational | nothing: the scorecard shows the score and "informational by default (would be REVIEW)" |

## Turning gates back on

```yaml
# .forge/policy.yaml (read from the target branch)
gate:
  default_demotions: false     # every dimension gates as its locked spec says, as before
dimensions:
  complexity:
    informational: false       # or restore just one
  structure:
    gate_on_score: true        # Structure's score thresholds gate again
```

A policy setting always wins over the default. `gate.require_risk_profile: true` also keeps Risk
gating: a team that asked Risk to hold PRs without a reviewed profile has opted it back in.

To pin today's defaults in your own policy, so a later Forge release with a new report doesn't
change them, run `forge propose-demotions docs/proof/2026-12-20-dimension-verdicts.json` and
paste the block it prints.

## What it doesn't change

- Scores, signals, explanations and the scorecard are the same; only the gate effect goes.
- An onboarded agent's risk budget still reads the Risk score.
- A check that couldn't run (a tampered locked spec, an unreadable custom dimension) still fails
  closed under `on_check_error`, demoted or not.
- Custom dimensions gate as their files say; the defaults cover built-in dimensions only.

The defaults are a table in code (`forge.policy.DEFAULT_INFORMATIONAL` and `DEFAULT_RULES_ONLY`)
tied to the published report by a test. A new report changes them only in a reviewed PR.
