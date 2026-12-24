# Bitbucket Cloud

Forge scores a Bitbucket pull request exactly as it scores a GitHub one: the same `forge score`, the same locked formulas, the same fingerprint. Only where the result goes differs. `forge post-bitbucket` posts the scorecard as one PR comment (updated on every run) and sets a **Forge compliance gate** build status on the PR's head commit.

```sh
export BITBUCKET_TOKEN=...            # or BITBUCKET_USERNAME + BITBUCKET_APP_PASSWORD
forge score --base origin/main --head "$PR_SHA" --json > scorecard.json
forge score --base origin/main --head "$PR_SHA" > scorecard.md
forge post-bitbucket --repository workspace/repo --pr 42 --sha "$PR_SHA" \
  --scorecard scorecard.json --markdown scorecard.md --policy .forge/policy.yaml
```

| Verdict | Build status |
|---|---|
| PASS | SUCCESSFUL |
| REVIEW | IN PROGRESS until enough people approve *after* the head commit (`review_approval.min_approvals`), then SUCCESSFUL; stays IN PROGRESS if the PR has moved past the scored commit |
| BLOCK, or no verdict | FAILED |

The agent registry check works as on GitHub (`--agent-check`, `--registry-required`).

## Where the gate must run

On GitHub, the gate runs from the default branch through `workflow_run`, so a PR can't edit the gate that judges it. **Bitbucket Pipelines runs a pull request's pipeline from the PR's own branch**, so a gate defined in the gated repository's `bitbucket-pipelines.yml` could be rewritten by the PR, and a token it can read could be used to post a fake status. Run the gate from a **separate repository** agents can't push to, instead:

1. Create a repository such as `workspace/forge-gate` with [examples/bitbucket/bitbucket-pipelines.yml](../examples/bitbucket/bitbucket-pipelines.yml), and give it a secured `BITBUCKET_TOKEN` variable. Only this repository holds the token that can set the status.
2. Trigger its `forge-gate` custom pipeline whenever a PR is created, updated or approved, with `TARGET_REPO`, `PR_ID`, `PR_SHA` and `DEST_BRANCH`. An Atlassian Automation rule for Bitbucket, or a small webhook relay calling the Pipelines API, can do this. Re-running on approval is how a REVIEW status turns green.
3. In the gated repository, require the **Forge compliance gate** build to pass before merging (merge checks), turn on *reset approvals when the source branch is modified*, and set a minimum number of approvals.

Forge also treats changes to `bitbucket-pipelines.yml` in the gated repository like any CI change: switching tests off is flagged as a test bypass.

## Differences from GitHub

- **Approvals aren't tied to a commit.** Bitbucket doesn't record which commit a reviewer approved, so Forge only counts approvals given after the head commit's date, excluding the PR's author and app users. Resetting approvals on change (step 3) closes the remaining gap.
- **No HTML in comments.** The scorecard's collapsible sections become plain headings.
- **Not built yet:** auto-approval, the trusted test-evidence and scanner jobs, and PRs from forks. GitLab comes next.
