# Scanner coverage

The Security dimension scores what the scanners found. It can't tell you what they never looked at: a PR that adds Go to a repo whose only scanner is Bandit gets a clean Security score because nothing scanned the Go. Scanner coverage lists the languages and file kinds a PR changes and, for each, which security scanner ran on it, which one is only set up in CI, and which have none.

It is **shown, never gated**. It doesn't change any score, the gate or the scorecard's fingerprint, and no policy setting makes it gate. Design and reasoning: [design/2026-12-21-scanner-coverage.md](design/2026-12-21-scanner-coverage.md).

```sh
# on its own (Markdown, or --json)
forge scanner-coverage --base origin/main --sarif semgrep.sarif osv.sarif

# on the scorecard, using the same trusted reports as the Security dimension
forge score --base origin/main --sarif semgrep.sarif osv.sarif --scanner-coverage
```

```
### Scanner coverage (informational)

2 of 5 changed file kinds have no scanner: go, terraform. Shown only; not scored or gated.

| File kind | Files | Scanned by | Status |
|---|---|---|---|
| dependencies | `go.mod` | osv-scanner | scanned |
| go | `svc/main.go` | none | **gap** |
| python | `app/views.py` | Semgrep | scanned |
| secrets | `app/views.py`, `go.mod`, `svc/main.go` +1 | gitleaks | set up in CI, no report |
| terraform | `infra/main.tf` | none | **gap** |
```

## Statuses

| Status | Means |
|---|---|
| scanned | A trusted SARIF report given with `--sarif` comes from a scanner that covers this kind |
| set up in CI, no report | A CI file at the trusted revision runs a scanner that covers it, but its report wasn't given to Forge. It may run, but Forge has no evidence it did on this PR |
| **gap** | Neither |

## File kinds

| Kind | Files |
|---|---|
| A language | By extension: `python`, `javascript`, `typescript`, `go`, `java`, `kotlin`, `scala`, `c`, `cpp`, `csharp`, `ruby`, `php`, `rust`, `swift`, `shell` |
| `terraform` | `*.tf` |
| `dockerfile` | `Dockerfile`, `Dockerfile.*`, `*.dockerfile` |
| `dependencies` | Manifests and lock files: `requirements*.txt`, `pyproject.toml`, `package.json`, lock files, `go.mod`, `Cargo.toml`, `pom.xml`, `Gemfile`, `composer.json` and the like |
| `github-actions` | `.github/workflows/*.yml` |
| `secrets` | Every changed file: any file can hold a secret |

Files under `node_modules`, `vendor`, `third_party`, `target`, `build`, `dist`, `out` and `.venv` are left out. Other files (Markdown, plain YAML, JSON) aren't tracked.

## Where coverage comes from

**Reports.** Each SARIF run's `tool.driver.name` is matched against a table of known scanners (Semgrep, Bandit, gosec, Brakeman, Psalm, SpotBugs/FindSecBugs, Flawfinder, ShellCheck, Snyk Code and Open Source, Trivy, Checkov, tfsec, KICS, Hadolint, zizmor, osv-scanner, Grype, pip-audit, OWASP Dependency-Check, dependency review, gitleaks, TruffleHog, detect-secrets). A known scanner covers what the table says, whatever files its findings name: gitleaks reporting a key in a `.py` file doesn't mean Python was analysed. CodeQL is read per run, from its query packs (`codeql/python-queries`) and `automationDetails.id`. Only the trusted `--sarif` reports count, the same ones the Security dimension scores; `--advisory` reports don't.

**An unknown scanner** covers only the kinds of files its findings name, and is listed as unrecognised. Say what it covers with `--scanner-covers NAME=area,area` (repeatable), e.g. `--scanner-covers AcmeScan=go,rust`.

**CI files** at the trusted revision (`--policy-ref`, default `--base`, never the PR's head): `.github/workflows/*.yml`, `.gitlab-ci.yml`, `bitbucket-pipelines.yml` and `.circleci/config.yml`. A scanner counts as set up when its name or action appears in one. CodeQL's languages come from the lines that mention a language (`languages:` or a `language:` matrix); if none can be read, CodeQL covers nothing and a note says so.

## Limits

- The table says what a scanner **can** scan, not which rules the repo turned on. Semgrep with only Python rules is still listed as covering Go.
- CI detection is text matching. A scanner named in a comment counts; one started from a script the workflow calls doesn't.
- Scanners set up outside the repo's files (GitHub's CodeQL default setup, a SaaS app) don't show as set up. Give their SARIF with `--sarif` to count them.
- It says whether a scanner covers a file kind, not whether it scanned the PR's exact revision. The Security dimension's trust rules for reports apply unchanged ([evidence.md](evidence.md)).
