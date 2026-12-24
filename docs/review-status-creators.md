# Who may set the REVIEW status `forge approve` acts on

`forge approve` (run by `forge-approval.yml` after a review) turns the **Forge compliance gate** status from *pending* to *success* when a REVIEW verdict has the approvals `.forge/policy.yaml` asks for. It only acts when the newest gate status on the commit is a REVIEW that the gate itself set, because that status names the verdict the approvals are checked against. Anything else (a PASS, a BLOCK, or a status from someone else) is left alone.

"The gate itself" means the GitHub login that created the status. By default that is `github-actions[bot]`, the identity of the workflow's own `GITHUB_TOKEN`. If the gate posts with a GitHub App's installation token instead, the status's creator is the App's bot login (for example `my-forge[bot]`), and `forge approve` ignores it until the policy names that login.

## Setting it

In `.forge/policy.yaml` on the target branch:

```yaml
gate:
  review_approval:
    status_creators:
      - "github-actions[bot]"   # the default; keep it while forge-approval.yml posts as Actions
      - "my-forge[bot]"         # the gate's GitHub App
```

- **Quote the logins.** In a flow list (`[a, b]`) YAML reads `[bot]` as a nested list and the policy fails to load.
- Logins are compared without regard to case, as GitHub does.
- The list can't be empty, and each entry must be a plain GitHub login (letters, digits and hyphens, at most 39 characters, optionally ending in `[bot]`). Wildcards, spaces and URLs are rejected when the policy loads.
- Leaving `status_creators` out keeps today's behaviour exactly: only `github-actions[bot]`.

The setting is read only from the trusted policy that `forge approve --policy` is given, which `forge-approval.yml` checks out from the default branch. Nothing in the PR (its files, its title, its statuses) can add a creator. Like any policy change, editing it changes the policy hash in later verdict fingerprints.

## Switching the gate to a GitHub App

`forge approve` reads the **newest** gate status. When it re-checks approvals it posts a new status itself, with whatever token `forge-approval.yml` uses. So the list must name every identity that posts the gate's status:

| Report job posts as | `forge-approval.yml` posts as | `status_creators` |
|---|---|---|
| Actions | Actions | leave it out (default) |
| App | Actions | `"github-actions[bot]"` and the App's login |
| App | App | the App's login alone (the tightest setting) |

Land the policy change first (or in the same PR as the workflow change), then switch the workflows. Removing `github-actions[bot]` is worth it once both jobs post as the App: any other workflow in the repo can post a status as `github-actions[bot]`, but only holders of the App's key can post as the App.

## What to list, and what not to

List only identities that **nothing but the gate** posts statuses with. A creator on this list can write a REVIEW status naming any verdict, and `forge approve` would then check approvals against it. In particular:

- Don't list people. Anyone with write access can post a commit status with their own token, so a person on the list could stand in for the gate.
- Don't list a shared bot or an App that other tools also use to post statuses.
- A machine user whose token only the gate's workflow holds is acceptable, but an App is better: its tokens are short-lived and scoped per installation.

Branch protection (the gate as a required check, code-owner review of `.forge/`) is still what keeps the list itself from being changed by a PR: see [trust-model.md](trust-model.md).

Design record: [design/2026-12-21-review-status-creators.md](design/2026-12-21-review-status-creators.md).
