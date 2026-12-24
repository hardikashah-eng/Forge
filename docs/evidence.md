# Evidence from other tools

Forge doesn't re-implement scanners, coverage tools or LLM reviewers. It reads what they produce, and keeps two kinds of evidence strictly apart:

| Kind | What | Scored? | In the fingerprint? |
|---|---|---|---|
| **Trusted evidence** | Reports from tools the trusted gate ran on the PR's code with the default branch's pinned versions and rules | Yes | Yes (the report's SHA-256) |
| **Advisory evidence** | Anything else, including LLM reviewers (CodeRabbit, Greptile, Claude and others) and scanners with unpinned rules | No, shown only | No |

That split keeps the scorecard deterministic: the same revisions and the same report files always give the same score, and nothing an LLM says can move the gate.

## Security findings (SARIF)

The **Security** dimension ([spec](../spec/scoring/security.v1.md)) reads [SARIF 2.1.0](https://docs.oasis-open.org/sarif/sarif/v2.1.0/sarif-v2.1.0.html), the common output of Semgrep (`--sarif`), CodeQL, osv-scanner (`--format sarif`, for dependency advisories), Trivy and most other scanners.

```sh
semgrep scan --config p/ci --sarif -o semgrep.sarif
osv-scanner scan source --format sarif --output osv.sarif .
forge score --base origin/main --sarif semgrep.sarif osv.sarif
```

Or set `FORGE_SARIF` to the report paths (separated by `:` on Linux and macOS). MCP: `score_pr(..., sarif_paths=[...])`, for that call only; without it, the server's own `FORGE_SARIF` applies.

Only findings on lines the PR added or modified count; everything else is reported as pre-existing. Critical and high findings block, medium goes to review. Without reports, Security is *not measured* and passes; reports that are named but missing or unreadable block.

**Trust.** A report only counts if the PR couldn't have shaped it. Run the scanner in a job the default branch controls, on the PR's code, with a pinned scanner version and rules from the default branch, and pass the report to the score job as an artifact (the same pattern as the trusted test evidence). A report produced by the PR's own workflow proves nothing. Wiring a pinned Semgrep and osv-scanner job into `forge-gate.yml` is the next slice of roadmap step 5.

## Coverage

Maintainability's changed-line coverage reads a Cobertura XML report named in `FORGE_COVERAGE`. The same trust rule applies; wiring it into the gate comes with the scanner job. LCOV support is planned.

## Advisory findings

```sh
forge score --base origin/main --advisory llm-review.sarif
```

Advisory SARIF is listed in a collapsed *Advisory findings* section of the scorecard for a person to read. It never changes a score, a gate or the fingerprint.
