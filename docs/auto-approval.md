# Risk-based auto-approval

Forge can approve the pull requests a reviewer would only rubber-stamp, so people spend their review time on the risky ones. It's **off by default**, it never merges, and every decision is deterministic and explained on the scorecard.

## Turn it on

In the default branch's `.forge/policy.yaml` (the gate reads it from there, never from the PR):

```yaml
auto_approve:
  mode: dry_run            # off | dry_run | approve
  authors: onboarded_agents  # onboarded_agents | people | anyone
  max_criticality: 0.3     # every changed path, from the reviewed risk profile
  max_lines: 400
  codeowners_protected: true # any path CODEOWNERS covers needs a person
  protected_paths:          # defaults shown
    - ".github/**"
    - ".forge/**"
    - "CODEOWNERS"
    - "**/CODEOWNERS"
    - "spec/**"
    - "**/*.lock"
    - "**/Dockerfile"
    - "**/migrations/**"
```

Start with `dry_run`: every scorecard says whether Forge *would* approve and, if not, every reason why. Move to `approve` once the decisions match your reviewers (see [Measuring agreement](#measuring-agreement)). In `approve` mode, Forge submits an approving review of the PR's exact head commit; a person still merges. GitHub only accepts that review if the repository (or organization) setting **Allow GitHub Actions to create and approve pull requests** is on; if it's off, the scorecard says the approval failed and the PR waits for a person.

An approval is for one commit. When a later push no longer qualifies (it touches a protected path, the gate stops passing, it grows past `max_lines`), or the policy moves to `dry_run`, Forge dismisses its own earlier approvals, because GitHub keeps counting an approval of an older commit unless branch protection dismisses stale approvals. People's approvals and other bots' are never touched. If the dismissal fails, the scorecard says the earlier approval still counts toward merging.

## Who qualifies

A PR qualifies only if **all** of these hold:

| Condition | Why |
|---|---|
| The gate is PASS (every dimension, compliance, tests, registry) | Auto-approval never overrides a REVIEW or BLOCK |
| The author is allowed by `authors`; an agent must be onboarded in the registry and within its risk budget | Agents earn autonomy by qualifying first ([agents.md](agents.md)); without a configured registry no agent qualifies |
| A reviewed `.forge/risk-profile.yaml` exists and puts every changed path at or below `max_criticality` | Without a reviewed profile Forge can't tell safe code from critical code, so nothing qualifies |
| At most `max_lines` lines changed | Large changes need a person |
| No changed path is protected (the list above, plus CODEOWNERS paths) | Workflows, policy, formulas, locks, migrations and owned code always need a person |

Renamed files count under both their old and new paths.

## Measuring agreement

Each scorecard records the decision in a hidden marker. Every decision is graded against what people did and what happened after merge:

| | Nobody requested changes, not reverted | Changes requested or reverted |
|---|---|---|
| **Forge would approve** | correct approval | wrong approval |
| **Forge held it** | unnecessary hold | correct hold |

`autoapprove.summarize` reports agreement (correct approvals plus correct holds, over all decisions) and the revert rate of PRs that qualified. The `forge agreement` command that pulls these from a repository's merged PRs, and the automatic stop when the revert rate of approved PRs passes a limit, come in the next slice (they use the outcome ledger in #24). Until then, keep `approve` mode for repos where you watch the reverts yourself.
