# GitLab

Forge scores a GitLab merge request exactly as it scores a GitHub pull request: the same `forge score`, the same locked formulas, the same fingerprint. `forge post-gitlab` posts the scorecard as one MR note (updated on every run) and sets a **Forge compliance gate** commit status on the MR's head commit. It works with gitlab.com and self-managed GitLab.

```sh
export GITLAB_TOKEN=...                       # api scope on the project
export GITLAB_API_URL=https://gitlab.example.com/api/v4   # or CI_API_V4_URL in GitLab CI
forge score --base origin/main --head "$MR_SHA" --json > scorecard.json
forge score --base origin/main --head "$MR_SHA" > scorecard.md
forge post-gitlab --project group/project --mr 42 --sha "$MR_SHA" \
  --scorecard scorecard.json --markdown scorecard.md --policy .forge/policy.yaml
```

| Verdict | Commit status |
|---|---|
| PASS | success |
| REVIEW | pending until `review_approval.min_approvals` people other than the author approve the MR while its head is still the scored commit, then success |
| BLOCK, or no verdict | failed |

The agent registry check works as on GitHub (`--agent-check`, `--registry-required`). Requests only go to the configured API root, over https.

## Where the gate must run

On GitHub the gate runs from the default branch, so a PR can't edit the gate that judges it. **GitLab runs a merge request's pipeline from the MR's own branch**, so a job in the gated project's `.gitlab-ci.yml` could be rewritten by the MR, and a token it can read could post a fake status. Use one of these instead, with the job in [examples/gitlab/forge-gate.gitlab-ci.yml](../examples/gitlab/forge-gate.gitlab-ci.yml):

- **Pipeline execution policy** (GitLab Ultimate): inject the job from a protected policy project into every pipeline of the gated project. MRs can't change policy jobs.
- **A separate gate project**: only it holds the token that can set the status. Trigger its pipeline for every MR update and approval (a webhook relay calling the pipeline trigger API) with `TARGET_PROJECT`, `MR_IID`, `MR_SHA` and `TARGET_BRANCH`.

Then, in the gated project: require the **Forge compliance gate** status before merging (for example as a required external status check, or *pipelines must succeed* when the policy job runs in the MR pipeline), turn on *remove all approvals when commits are added*, and set the number of required approvals.

Forge also treats changes to `.gitlab-ci.yml` like any CI change: switching tests off is flagged as a test bypass.

## Differences from GitHub

- **Approvals aren't tied to a commit** in the API. Forge only counts them while the MR's head is still the commit it scored, and excludes the author and bot users; resetting approvals on new commits closes the gap.
- **Not built yet:** auto-approval, the trusted test-evidence and scanner jobs on GitLab, and fork MRs.
