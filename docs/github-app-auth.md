# GitHub App auth for the gate

The gate posts its scorecard comment and the **Forge compliance gate** status with a token. Today that is the workflow's own `GITHUB_TOKEN` (`FORGE_GITHUB_TOKEN: ${{ github.token }}` in `forge-gate.yml` and `forge-approval.yml`), which needs no secret but posts as `github-actions[bot]` with whatever the job's `permissions:` allow.

`forge app-token` lets the gate post as a **GitHub App** instead, with a token that lives at most an hour, is scoped to one repository and asks for two permissions. It is **opt-in**: nothing changes until you edit your workflows. Design and threat model: [design/2026-12-21-github-app-auth.md](design/2026-12-21-github-app-auth.md); decision record: [adr/0001-gate-github-app-auth.md](adr/0001-gate-github-app-auth.md).

## Three ways to get the token

| Mode | Secret stored in the repo | Needs | Use when |
|---|---|---|---|
| `GITHUB_TOKEN` (today, default) | none | nothing | you don't need an App identity |
| `forge app-token --mode oidc` (keyless) | **none** | a token-exchange service you run, which holds the App key; `id-token: write` on the report job | you want an App identity without a key in any repo |
| `actions/create-github-app-token` or `forge app-token --mode app-key` | the App's **private key** | the key as a secret; `--mode app-key` also needs the optional `cryptography` package | you have no exchange service; the key must be rotated and protected |

The keyless mode is the one this feature is for. The key mode is a documented fallback.

## Keyless: exchange the job's OIDC token

```yaml
permissions:
  contents: read
  id-token: write          # only on the report job, which never runs PR code
steps:
  - name: Mint a short-lived App token
    id: app
    env:
      FORGE_TOKEN_EXCHANGE_URL: ${{ vars.FORGE_TOKEN_EXCHANGE_URL }}
    run: forge app-token --mode oidc --permission statuses=write --permission pull_requests=write
  - name: Post
    env:
      FORGE_GITHUB_TOKEN: ${{ steps.app.outputs.token }}
    run: forge post ...
  - name: Revoke
    if: always() && steps.app.outputs.token != ''
    env:
      FORGE_GITHUB_TOKEN: ${{ steps.app.outputs.token }}
    run: forge app-token --revoke
```

A full report job is in [examples/github-app/report-job.yml](../examples/github-app/report-job.yml).

What happens:

1. Forge asks the runner for the job's OIDC token with audience `forge-gate` (`--audience` to change it).
2. It sends that token, the repository and the permissions to the exchange URL (HTTPS only).
3. The service verifies the token and its claims, mints an installation token for that one repository with exactly those permissions, and returns GitHub's response shape (`token`, `expires_at`, `permissions`).
4. Forge refuses the token if it lacks a permission it asked for, has any it didn't ask for (`metadata` aside), is already expired or isn't token-shaped. A token it refuses is revoked first.
5. Forge masks the token in the log (`::add-mask::`) and writes it to the step's outputs (`token`, `token_expires_at`), or with `--to-env` to `FORGE_GITHUB_TOKEN` in `$GITHUB_ENV`. It never prints it, and refuses to run outside GitHub Actions.

### What the exchange service must check

The service is yours to run: it holds the App's key and is the trust anchor. After verifying the OIDC token's signature against GitHub's published keys (issuer `https://token.actions.githubusercontent.com`), it must refuse the exchange unless every rule below holds. `forge.ghauth.check_claims` and `check_requested` implement them, so a Python service can import them:

| Claim | Must be | Why |
|---|---|---|
| `iss` | `https://token.actions.githubusercontent.com` | only GitHub Actions |
| `aud` | the gate's audience (`forge-gate`) | a token minted for another service can't be replayed here |
| `exp` | in the future | no stale tokens |
| `repository_id` and `repository` | your repository | IDs survive renames and can't be re-registered |
| `ref` | `refs/heads/<default branch>` | runs from a PR branch are refused |
| `workflow_ref` | `<owner>/<repo>/.github/workflows/forge-gate.yml@refs/heads/<default branch>` | only the gate workflow, as it is on the default branch |
| `event_name` | `workflow_run` | the gate's trigger; never `pull_request` |
| requested permissions | at most `pull_requests: write`, `statuses: write` | a stolen exchange can't widen the token |

For `forge-approval.yml`, add a second policy with its own `workflow_path` (and its trigger) rather than widening the first.

## Fallback: the App's private key

`actions/create-github-app-token@v3` is GitHub's own action: give it `client-id` and `private-key`, the `permission-*` inputs and `repositories`, and it masks the token and revokes it when the job ends. The example workflow shows it as Option B.

`forge app-token --mode app-key` does the same from Forge (key in `$FORGE_APP_PRIVATE_KEY`, never an argument; client ID in `--client-id` or `$FORGE_APP_CLIENT_ID`). It signs the App JWT with RS256, 60 seconds backdated and 9 minutes long (GitHub's limit is 10). Signing needs the `cryptography` package, which Forge does not depend on; without it the command fails with a clear message, and its tests are skipped. Prefer the action.

Either way the key is a long-lived secret: store it as an environment secret limited to the default branch, rotate it, and keep it out of jobs that run PR code.

## Before you switch

- **REVIEW approvals.** `forge approve` only acts on a REVIEW status whose creator is `github-actions[bot]` (`github.current_review_verdict`). A status posted as an App has the App's bot as creator, so until that check accepts your App's login, switch the report job only if `gate.review_approval.required` is false, or switch `forge-approval.yml` at the same time **and** land the follow-up that names the accepted creator. This is listed under follow-ups in the design doc.
- **Required check.** Rulesets can name a GitHub App as the expected source of a required status check, but GitHub's docs describe that for an App that has submitted a *check run*, and don't say it covers *commit statuses*, which is what the gate posts. So don't count on it yet: the residual risk in [trust-model.md](trust-model.md) (another workflow posting a status with the same name) stays, closed as today by CODEOWNERS on `.github/`. Posting a check run as the App is a follow-up.
- **Install scope.** Install the App only on the repositories it gates, with only *Commit statuses: write* and *Pull requests: write*.

## Command reference

```text
forge app-token [--mode oidc|app-key] [--repository OWNER/NAME]
                [--permission NAME=LEVEL ...]       default: pull_requests=write, statuses=write
                [--exchange-url URL] [--audience AUD]      oidc
                [--client-id ID] [--installation-id N]     app-key ($FORGE_APP_PRIVATE_KEY)
                [--output-name NAME | --to-env]
forge app-token --revoke                                    revokes $FORGE_GITHUB_TOKEN
```

Exit status 2 on any error; the message never contains a token.
