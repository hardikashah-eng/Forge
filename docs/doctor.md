# forge doctor: check a repository's Forge setup

`forge doctor` reads how a repository has set Forge up and prints a concrete fix for each gap. It is read-only, it changes nothing, and it never gates: it exits 0 unless you pass `--strict`.

```sh
forge doctor                                   # reads origin/HEAD (the default branch)
forge doctor --json                            # the same, as JSON
FORGE_GITHUB_TOKEN=... forge doctor --repository owner/name   # also reads the required checks
forge doctor --strict                          # exit 1 when any check fails (for a scheduled job)
```

It reads every file from one revision: the default branch (`origin/HEAD`, or the checked-out branch when there is no remote), or `--rev`. That is where the gate, its workflows and its policy run from, so edits in your working tree or in an open PR don't change the answer.

## What it checks

| Check | Fails or warns when | Fix it prints |
|---|---|---|
| `policy` | `.forge/policy.yaml` is missing (warn: built-in defaults apply) or doesn't load (fail) | add it from Forge's own, or fix the error shown |
| `policy.mode` | the policy is in shadow mode (info) | switch to `enforce` once the shadow verdicts look right |
| `gate.workflow` | no workflow runs `forge score` or `forge post` or uses Forge's action (fail; info when `.gitlab-ci.yml` or `bitbucket-pipelines.yml` runs it) | copy `forge-request.yml` and `forge-gate.yml` |
| `gate.trigger` | the gate runs on `pull_request`, from the PR's own branch (fail); on `pull_request_target` (warn); or its `workflow_run` waits for a workflow name that doesn't exist (fail) | trigger it with `workflow_run` from a no-permission request workflow |
| `gate.pins` | an action in the gate isn't pinned to a full commit SHA (warn) | `uses: owner/action@<sha> # tag` |
| `gate.permissions` | no workflow-wide `permissions` (fail); workflow-wide writes or `id-token: write` (warn); a job that can push (warn); a job with `id-token: write` (info) | `permissions: {}` at the top, each job asks for its own |
| `gate.checkout` | `actions/checkout` keeps the token on disk (warn) | `persist-credentials: false` |
| `scanners.sarif` | the gate doesn't pass scanner SARIF to `forge score`, so the Security dimension is *not measured* (warn); names any workflow that already produces SARIF | run a pinned scanner in a job the gate controls and pass `--sarif` ([evidence](evidence.md)) |
| `codeowners` | no CODEOWNERS, or it doesn't cover the gate workflows and `.forge/policy.yaml` (warn) | own `/.github/` and `/.forge/` |
| `required.check` | `Forge compliance gate` isn't a required status check on the branch (fail); skipped without `--repository` and a token | make it required in branch protection or a ruleset |

`required.check` is the only check that uses the network. It reads classic branch protection (`GET /repos/{repo}/branches/{branch}`) and rulesets (`GET /repos/{repo}/rules/branches/{branch}`) with a token from `FORGE_GITHUB_TOKEN` or `GITHUB_TOKEN`; a token that can read the repository is enough. If the API can't be read the check is skipped with the reason, never passed.

## What it doesn't do

- **It never changes anything.** No file is written, no setting is changed, nothing is posted.
- **It never gates a PR.** It isn't part of `forge score`, its findings aren't in the scorecard or the fingerprint, and `--strict` only changes its own exit code.
- **It doesn't prove the gate is safe.** It checks the common setup mistakes; [the trust model](trust-model.md) explains the rest (for example, that the tests job runs PR code only as the sandbox user).
- **GitHub Actions only for workflow checks.** When the gate runs from `.gitlab-ci.yml` or `bitbucket-pipelines.yml`, `gate.workflow` says so (info) and the policy, SARIF and CODEOWNERS checks still run; checking those pipelines' triggers, pins and permissions, and their required-check settings, is a follow-up.

Design record: [2026-12-21-forge-doctor](design/2026-12-21-forge-doctor.md).
