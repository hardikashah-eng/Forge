# ADR 0001: How the gate authenticates as a GitHub App

- Status: **accepted for an opt-in path**; the shipped workflows are unchanged
- Date: 2026-12-21
- Backlog: FRG-27 (proposed P2)
- Design: [../design/2026-12-21-github-app-auth.md](../design/2026-12-21-github-app-auth.md)

## Context

The gate posts its status and comment with the workflow's `GITHUB_TOKEN`. Acting as a GitHub App gives Forge its own identity on outside repos, but the standard way, an App private key stored as a secret, is a long-lived credential every adopting repo would have to protect and rotate. Who can mint a token, and with what, is hard to change once repos have adopted it.

## Decision

1. `FORGE_GITHUB_TOKEN` stays the only interface the commands read. How it is obtained is decided in the workflow.
2. The **recommended** App path is keyless: the report job trades its Actions OIDC token, at a token-exchange service the owner runs, for an installation token. The service must bind the exchange to the gate workflow file on the default branch of one repository ID, triggered by `workflow_run`, with audience `forge-gate`, and never grant more than `pull_requests: write` and `statuses: write`. Forge ships these rules as `forge.ghauth.check_claims`/`check_requested`.
3. The **fallback** is `actions/create-github-app-token` with the private key as a secret, documented as not keyless. Forge's own key signer (`--mode app-key`) is optional and needs `cryptography`, which Forge does not add as a dependency.
4. Every minted token is scoped to one repository, asks for named permissions only, is refused if it has more or fewer, is masked before being written, and is revoked at the end of the job.
5. The default stays `GITHUB_TOKEN` until the follow-ups in the design (approval creator check, sandbox-org verification) are done.

## Consequences

- No key in adopting repos on the recommended path; the trust anchor moves to the owner's exchange service.
- Opt-in means no protection until a repo switches; switching is two steps and reverting is removing them.
- `forge approve` must learn to accept the App's bot as the status creator before REVIEW approval works with App-posted statuses.
- The exchange contract is Forge-specific; if GitHub documents a native OIDC-to-App-token exchange, it becomes another provider and this ADR is revisited.

## Alternatives considered

`GITHUB_TOKEN` only (kept as default); App key as a secret (fallback); hand-rolled RSA signing (refused: not constant-time); changing `forge-gate.yml` now (refused: conflicts with open work and makes a security change a default). Details in the design doc.
