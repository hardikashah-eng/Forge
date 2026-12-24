# Keyless GitHub App auth for the gate

Status: **built, opt-in** (backlog FRG-27, proposed P2, roadmap step 7 "Platforms", April slice "Beyond GitHub"). December 21, 2026.

Nothing here changes a locked spec, the score, the fingerprint or the shipped workflows. The gate keeps using `GITHUB_TOKEN` until an owner edits their workflows. Decision record: [../adr/0001-gate-github-app-auth.md](../adr/0001-gate-github-app-auth.md). User docs: [../github-app-auth.md](../github-app-auth.md).

## Problem

The gate's report job posts the scorecard comment and the **Forge compliance gate** status with the workflow's `GITHUB_TOKEN`. That works and needs no secret, but:

- every status and comment comes from `github-actions[bot]`, the same identity any workflow in the repo has, so the gate's status can't be told apart from one another workflow posts (the residual risk in [trust-model.md](../trust-model.md));
- outside repos that install Forge as a product (FRG-21, "GitHub App with one-click install") expect a Forge App identity;
- the usual way to act as an App, a private key stored as a repository secret, adds a long-lived credential that must be rotated and could leak from any job that can read secrets.

## The backlog item and the goal

| | |
|---|---|
| Item | FRG-27 "Keyless gate auth: GitHub App token from the Actions OIDC token, policy pinned to the gate workflow on the default branch" (proposed P2, ~2 days, depends on FRG-21) |
| Verification | The gate gets a short-lived installation token with no private-key secret; a run from another branch or workflow is refused in a sandbox org |
| Validation | An outside repo installs the gate with no key to store or rotate, and the trust-model doc explains the binding |
| Goal | Roadmap step 7: Forge usable on repos it doesn't own, without asking them to manage keys |

The backlog row cites a GitHub preview of December 18 for minting App tokens from the Actions OIDC token. **We could not confirm that preview on docs.github.com or the GitHub changelog** (the copy of the changelog's Actions label we could read ends in November 2026, and the App and OIDC pages below don't mention it). So this design does not depend on it: the exchange is done by a service the owner runs, behind a small documented contract. If GitHub ships a native exchange, it becomes one more provider (follow-up).

## Goals and non-goals

Goals:

- A keyless path: no App private key in the repository or its secrets.
- Tokens bound to the gate: the exchange refuses any run that isn't the gate workflow on the default branch of the right repository, triggered by `workflow_run`.
- Least privilege: one repository, `pull_requests: write` and `statuses: write` by default; the token is refused if GitHub (or the service) grants more or less.
- Short life: installation tokens expire in an hour; Forge records `expires_at`, refreshes in-process before the last 5 minutes, and revokes at the end of the job.
- Tokens never logged: not in `repr`, exceptions, stdout or stderr; masked in Actions before they are written to an output.
- Fully tested without network: fake transport, fake clock.
- No new dependency.

Non-goals:

- Running the exchange service (that's the owner's, see follow-ups for a reference implementation).
- Changing `forge-gate.yml` or `forge-approval.yml` (open PR #52 edits `forge-gate.yml`; this ships an example under `examples/` instead).
- Changing how `forge post`, `forge approve` or other commands read their token (`FORGE_GITHUB_TOKEN` stays the interface).
- Posting check runs instead of commit statuses.
- GitLab and Bitbucket equivalents.

## GitHub facts this rests on

Confirmed on docs.github.com and github.com/actions on December 21, 2026:

| Fact | Source |
|---|---|
| App JWT: RS256; claims `iat` (60 s in the past advised for drift), `exp` no more than 10 minutes ahead, `iss` the client ID (recommended) or app ID; sent as `Authorization: Bearer` | [Generating a JWT for a GitHub App](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-json-web-token-jwt-for-a-github-app) |
| `POST /app/installations/{installation_id}/access_tokens`, body `repositories` (names, up to 500), `repository_ids`, `permissions`; omitted permissions mean all the App has; a token can't get permissions the App lacks; expires after 1 hour | [Generating an installation access token](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app), [REST: Apps](https://docs.github.com/en/rest/apps/apps) |
| Response 201 with `expires_at`; `checks`, `statuses`, `pull_requests`, `issues`, `contents` take `read` or `write` | [REST: Apps](https://docs.github.com/en/rest/apps/apps) |
| `GET /repos/{owner}/{repo}/installation` needs a JWT, returns 200 | [REST: Apps](https://docs.github.com/en/rest/apps/apps) |
| `DELETE /installation/token` revokes the installation token used, 204 | [REST: App installations](https://docs.github.com/en/rest/apps/installations) |
| Stateless installation token format (`ghs_APPID_JWT`) rolling out since April 27, 2026: don't assume 40 characters | [Generating an installation access token](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app) |
| A job needs `permissions: id-token: write` to get an OIDC token; `ACTIONS_ID_TOKEN_REQUEST_URL` and `ACTIONS_ID_TOKEN_REQUEST_TOKEN`; the token is in `value` | [Configuring OIDC in cloud providers](https://docs.github.com/en/actions/security-for-github-actions/security-hardening-your-deployments/configuring-openid-connect-in-cloud-providers) |
| OIDC `iss` is `https://token.actions.githubusercontent.com`; default `aud` is the owner's URL, a custom one via `&audience=` on the request URL; claims `repository`, `repository_id`, `ref`, `workflow_ref`, `job_workflow_ref`, `event_name`, `run_id`, `runner_environment` | [OpenID Connect reference](https://docs.github.com/en/actions/reference/security/oidc) |
| `actions/create-github-app-token@v3`: inputs `client-id` (or legacy `app-id`), `private-key`, `owner`, `repositories`, `permission-<name>`, `skip-token-revoke`; output `token`; masked; revoked in the post step | [actions/create-github-app-token](https://github.com/actions/create-github-app-token), [Making API requests with an App in Actions](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/making-authenticated-api-requests-with-a-github-app-in-a-github-actions-workflow) |
| A ruleset can name a GitHub App as the expected source of a required status check; the docs describe this for an App that has submitted a check run | [Available rules for rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets) |

## Design

`src/forge/ghauth.py` (new, standard library only):

- `Token(value, source, expires_at, permissions)`: frozen; `value` is excluded from `repr`. `needs_refresh(now, margin)`.
- `TokenProvider` protocol with three providers:
  - `EnvTokenProvider`: `FORGE_GITHUB_TOKEN`, then `GITHUB_TOKEN` (today's behaviour, unknown expiry).
  - `OidcExchangeProvider`: GET the OIDC token for an audience (default `forge-gate`), POST it as a bearer to the exchange URL with `{repository, permissions}`, check the response.
  - `AppJwtProvider`: sign the App JWT, look up the repository's installation (or take its ID), POST for a token scoped to that one repository name with the asked permissions, check the response.
- `check_granted`: every permission asked for must be granted at that level or above, and nothing else (`metadata` aside) and nothing at a higher level. A token that fails is revoked (best effort) before the error.
- `RefreshingTokenSource`: mints again when the current token has less than 5 minutes left.
- `revoke(token)`: `DELETE /installation/token`.
- `ExchangePolicy`, `check_claims`, `check_requested`: the binding rules for the exchange service.
- `Transport` and `Clock` are plain callables; the real transport refuses non-HTTPS URLs, and every URL Forge builds or is given (API, exchange, OIDC request) is checked for HTTPS too.

`src/forge/commands/app_token.py` (new, discovered): `forge app-token` mints with the chosen provider and publishes the token as a step output (or `FORGE_GITHUB_TOKEN` in `$GITHUB_ENV` with `--to-env`), after `::add-mask::`. It refuses outside GitHub Actions and never prints the token. `--revoke` revokes `FORGE_GITHUB_TOKEN`. The App key is read only from `$FORGE_APP_PRIVATE_KEY`, never an argument (arguments are visible in process listings).

Tokens written to `$GITHUB_OUTPUT`/`$GITHUB_ENV` must match `[A-Za-z0-9_.-]{20,4096}`, so a malicious or broken exchange can't inject a second line (for example `PATH=...` into `$GITHUB_ENV`).

### Flow

```mermaid
sequenceDiagram
  participant R as report job (default branch, id-token: write)
  participant A as Actions OIDC provider
  participant S as token-exchange service (owner's, holds App key)
  participant G as GitHub API
  R->>A: GET ACTIONS_ID_TOKEN_REQUEST_URL&audience=forge-gate
  A-->>R: OIDC JWT (repository_id, ref, workflow_ref, event_name, ...)
  R->>S: POST {repository, permissions}, Authorization: Bearer OIDC JWT
  S->>S: verify signature (GitHub JWKS), check_claims, check_requested
  S->>G: App JWT -> POST /app/installations/{id}/access_tokens {repositories:[name], permissions}
  G-->>S: 201 {token, expires_at, permissions}
  S-->>R: same body
  R->>R: check_granted, mask, write step output
  R->>G: forge post (status + comment) as the App
  R->>G: DELETE /installation/token (always)
```

### Where it sits

```mermaid
flowchart LR
  subgraph gate ["forge-gate.yml (default branch)"]
    find --> tests["tests (sandbox, no token)"] --> score["score (read-only)"] --> report
  end
  report -- "forge app-token (OIDC)" --> sts["exchange service"]
  sts -- "App key never leaves" --> gh["GitHub API"]
  report -- "FORGE_GITHUB_TOKEN = App token" --> gh
```

Only the report job, which never checks out or runs PR code, gets `id-token: write`.

## Alternatives

| Option | Why not (as the default) |
|---|---|
| Keep `GITHUB_TOKEN` only | Stays the default. Gives no App identity; fine for Forge's own repo. |
| `actions/create-github-app-token` with the private key as a secret | GitHub's supported path and the documented fallback, but it's exactly the long-lived key FRG-27 wants to avoid. |
| Sign the App JWT in Forge with the key (`--mode app-key`) | Same key problem, and RS256 needs `cryptography`, which Forge doesn't depend on. Kept as an optional provider for self-hosted runners and tests; skipped cleanly without the library. |
| Hand-rolled RSA in pure Python | Not constant-time and easy to get subtly wrong; refused. |
| A cloud KMS signs the JWT (key never exportable) | Good for the exchange service's own key storage; it still needs a service. A natural backend for the follow-up reference service. |
| GitHub's native OIDC-to-App-token exchange (the backlog's Dec 18 preview) | Couldn't be confirmed on docs.github.com; add as a provider when documented. |
| Change `forge-gate.yml` in this PR | Conflicts with open PR #52 and makes an opt-in security change a default. Example under `examples/` instead. |

## Testing

`tests/test_github_app_auth.py`, no network, fixed clock:

- `repr` never shows the token; refresh only near expiry; unknown expiry never refreshes.
- Permission parsing, validation and the default minimum; empty requests refused (they'd mean "everything").
- Granted-permission check: missing, extra and wider permissions refused; a refused token is revoked.
- OIDC: the audience query is added correctly to a URL that already has a query; the runner's request token and the OIDC token go only where they belong; missing `id-token: write` and a non-HTTPS exchange are refused before any call; expired, malformed (newline), unscoped and token-less responses refused.
- Errors carry the status and URL path, never a token or query string.
- Refreshing source mints again inside the margin.
- Exchange policy: the gate workflow on `main` via `workflow_run` passes; another branch, workflow file, workflow on another ref, event, repository ID, audience, issuer or an expired token is refused; permissions above the policy refused.
- App JWT (when `cryptography` is importable): header and claims match GitHub's rules, lifetime under 10 minutes, signature verifies; installation lookup and repository-scoped request body; a non-key refused; without `cryptography` the error names it.
- `forge app-token`: masks then writes the output (or `$GITHUB_ENV`), refuses outside Actions, configuration errors exit 2 with no token, the subcommand is registered.

Not tested here: a live exchange against a sandbox org (the backlog's verification). That needs the exchange service and an App installed on a sandbox org.

## Risks and threat model

| Threat | Mitigation | Residual |
|---|---|---|
| A PR's workflow asks for an OIDC token and exchanges it | `ref` and `workflow_ref` must be the gate file on the default branch; `event_name` must be `workflow_run` | Relies on the service enforcing it; `check_claims` is the reference |
| Someone edits the gate workflow on the default branch | Same as today: CODEOWNERS on `.github/`, branch protection | Unchanged |
| A step in the report job is compromised (e.g. a third-party action) and reads the token | Token is one repository, two permissions, one hour, revoked at job end; only first-party actions in that job | A compromised step can act within those limits for the job's life |
| The exchange returns a broader token | `check_granted` refuses and revokes it | — |
| The exchange returns a value that injects into `$GITHUB_ENV` | Token format check before writing | — |
| OIDC token replayed to another service | Audience `forge-gate`; services must check `aud` | Depends on other services checking `aud` |
| Token in logs | `repr` excluded, errors redacted, `::add-mask::` before writing, no printing | Masking is the runner's; it can't help if a later step transforms the value |
| Exchange service compromise | Out of Forge's scope; it holds the App key | Same as any key holder; run it with KMS and audit logs |
| `forge approve` ignores App-posted REVIEW statuses | Documented "Before you switch"; follow-up to accept a configured creator | Until then, switch only with `review_approval.required: false` |
| Stateless longer token format | No 40-character assumption; up to 4096 characters accepted | — |

## Trade-offs and assumptions

- **Opt-in, no workflow change.** Safer and reversible: removing two steps restores `GITHUB_TOKEN`. The cost is that nobody is protected until they adopt it.
- **The exchange contract is Forge's own** (POST, bearer OIDC token, body `{repository, permissions}`, GitHub's response shape). Assumed reasonable for an owner-run service; it may need an adapter for existing exchange services.
- **Default audience `forge-gate`** rather than GitHub's default (the owner's URL), so tokens meant for Forge's exchange aren't accepted by services that keep the default, and the other way round.
- **Default permissions `pull_requests: write`, `statuses: write`.** Assumed sufficient for `forge post` (status, comment, reviews, PR author, statuses) and `forge approve`. Commands that need more (e.g. auto-approval) pass `--permission`.
- **Exact-match permission check.** Refusing a token with *more* permissions is stricter than GitHub needs; it catches a misconfigured service early, at the cost of a failed run instead of a working one.
- **Assumption, to be checked in a sandbox org:** for a `workflow_run`-triggered gate, `ref` is the default branch and `workflow_ref` names `forge-gate.yml@refs/heads/<default>`. The OIDC reference defines both claims but doesn't spell out their values for `workflow_run`.
- **Assumption:** a commit status created with an installation token shows the App's bot as `creator`, which is why `forge approve` needs the follow-up.
- `cryptography` happens to be installed in dev environments through `mcp` → `pyjwt[crypto]`, but the gate installs Forge without extras, so the key provider is optional and its tests skip without it.

## Follow-ups

1. Small shared-file PR: `github.current_review_verdict` accepts a configured creator login (e.g. `FORGE_STATUS_CREATOR`) so App-posted REVIEW statuses can be approved. Merge first before anyone switches with `review_approval.required: true`.
2. A reference exchange service (container or serverless) that verifies the OIDC signature against GitHub's JWKS, applies `check_claims`, signs with a KMS-held App key, and logs each exchange.
3. Sandbox-org run of the verification column: token minted, other branch and other workflow refused.
4. One-line link from [trust-model.md](../trust-model.md) section A to this page (after #52, which edits that file, merges).
5. Post a check run as the App, so rulesets can pin the required check to the App.
6. A provider for GitHub's native exchange, if the preview the backlog mentions is documented.
7. Switch `forge-gate.yml`'s report job (and `forge-approval.yml`) to the App once 1 to 3 are done, in its own PR with a `Forge-Test-Change:` trailer.
