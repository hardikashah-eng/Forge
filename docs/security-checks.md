# Security checks on this repo

[`.github/workflows/security.yml`](../.github/workflows/security.yml) runs three free checks on every pull request, on every push to `main`, and every Monday (new advisories appear without any change here).

| Job | Tool | Fails when | Cost |
|---|---|---|---|
| Dependency review | [`actions/dependency-review-action`](https://github.com/actions/dependency-review-action) | A PR adds or updates a dependency (Python or a GitHub Action) with a known vulnerability of moderate severity or higher | Free for public repositories. A private repository needs GitHub Code Security. |
| Dependency audit | [`pip-audit`](https://github.com/pypa/pip-audit) (Apache-2.0) | Anything `pyproject.toml` resolves to today, extras included, has a known vulnerability | Free |
| Secret scan | [`gitleaks`](https://github.com/gitleaks/gitleaks) CLI (MIT) | A secret is found anywhere in the history | Free. The CLI is used rather than `gitleaks-action`, which needs a licence key for organisation-owned repos. |

## How they run

- A read-only token and no secrets. A pull request from a fork gets the same checks.
- Actions are pinned to commit hashes and the tools to versions; the gitleaks download is checked against its published SHA-256.
- The dependency audit reads `pyproject.toml` as data. Nothing from the checkout is built or run.
- Dependency review needs GitHub's dependency graph. The job first asks the graph for the PR's dependency diff; if GitHub answers 403 or 404 (graph switched off), the job passes with a "Dependency review skipped" warning and a note in the run summary instead of failing every PR. Any other answer runs the review as usual. Turn the graph on under *Settings > Code security > Dependency graph* and the review gates again with no change here.
- Checkouts don't keep the token in the workspace (`persist-credentials: false`).

## What they don't do

- **They aren't part of the Forge gate.** They run on `pull_request`, from the PR's branch, so a PR can edit this workflow; `.github/` needs code-owner review for that reason. To make a check binding, add its job name as a required status check on `main`.
- **They don't feed the Security dimension yet.** The gitleaks report is kept as a SARIF artifact so a trusted job in the gate can read it later (roadmap step 5).
- **The audit isn't reproducible day to day.** Forge has no lock file and leaves some dependencies as ranges, so the audited versions are whatever resolves on the day.

## When a check fails

- **Dependency review or audit:** move to a fixed version. If no fix exists and the vulnerable code isn't reachable, ignore that one advisory by id (`pip-audit --ignore-vuln <id>`) with a comment saying why.
- **Secret scan:** treat the secret as leaked: revoke it first, then remove it. For a false positive such as a test fixture, add an allowlist entry in a `.gitleaks.toml` at the repo root, scoped to that path.

## Updating the pins

Change the commit hash and the version comment together. For gitleaks, change `GITLEAKS_VERSION` and `GITLEAKS_SHA256` together, taking the hash from the release's `checksums.txt`.
