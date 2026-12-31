# Demotion: dimensions that don't beat PR size never gate

The [proof report](publishing-proof.md) gives each dimension a verdict. A dimension earns
**gating** by beating "flag the largest PRs"; otherwise it is **informational**. Policy is
where that verdict takes effect:

```yaml
# .forge/policy.yaml, read from the target branch
dimensions:
  readability:
    informational: true
```

## What changes

- The dimension is scored, explained and posted as before. Its formula and score don't change.
- Its gate is always PASS, whether it would have come from a score threshold or from one of its
  own rules (an undeclared break in Breaks, a new import cycle in Structure). The scorecard
  says so: `informational by policy, doesn't gate (would be REVIEW)`.
- In a change set, a dimension demoted in every linked repo doesn't gate the set. If one repo
  still gates on it, the set does too.
- An onboarded agent's risk budget still applies to the Risk score, even if Risk is demoted.
- The setting is part of the policy, so it is part of the verdict's fingerprint.

## What can't be demoted

- **Compliance and Security.** They gate on evidence (failed checks, weakened tests, scanner
  findings), not on a prediction, and the replay doesn't measure them. A policy that marks
  either one informational is rejected.
- **A check that couldn't run.** If a dimension's locked spec was changed, its risk profile is unusable, or a custom
  dimension file can't be read, the result still follows `on_check_error`.

Demoting Risk also switches off `gate.require_risk_profile`, because that rule gates through
Risk. Demoting Breaks or Structure switches off their blocking rules, so weigh that when
reviewing the change: the proof measures the score, not each rule.

## From the report to the policy

```sh
forge propose-demotions proof/dimension-verdicts.json --repo .
```

It prints the `dimensions:` block with every measured dimension's verdict applied, keeping your
other settings. A dimension that now earns its gate is restored. It never writes the policy:
paste the block into `.forge/policy.yaml` in a reviewed PR that links the report.

Too little data counts as informational too (fewer than 30 positives), so read the report's
*Why* column first: "not proven" and "doesn't beat PR size" are different findings.

Since the first report ([2026-12-20](proof/2026-12-20.md)), six dimensions are informational
**by default** and Structure's score doesn't gate (its new-cycle rule still does): see
[default-gates.md](default-gates.md) and [ADR 0003](adr/0003-default-demotions.md). A policy
setting always wins over the default, so `propose-demotions` writes `informational: false` for a
dimension that earns its gate back.
