# Security baseline: which findings a PR really adds

The **Security** dimension counts a scanner finding when it sits on a line the PR added or modified ([spec](../spec/scoring/security.v1.md)). That rule needs only the head's report, but it can be wrong both ways:

- **It misses** a finding the PR causes on a line it didn't touch: new input reaching an old sink, a dependency bump reported against an unchanged line, a new call that makes an old function exploitable.
- **It counts** a finding that was already there when the PR moved or edited its line.

A second scan, of the PR's merge base, by the same trusted job, settles both. `forge sarif-baseline` compares the two and shows where they disagree with the line rule. It is **shown only**: it never changes Security's score, its gate or the scorecard's fingerprint.

```sh
# The trusted job scans the merge base and the head with the same pinned scanner and rules.
forge sarif-baseline --base origin/main \
  --base-sarif base/semgrep.sarif base/osv.sarif \
  --head-sarif head/semgrep.sarif head/osv.sarif

# Or add the section to the scorecard: --sarif is the head scan, as before.
forge score --base origin/main --sarif head/semgrep.sarif --base-sarif base/semgrep.sarif
```

MCP: `sarif_baseline(repo_path, base, base_sarif=[...], head_sarif=[...])`.

## What it shows

| Row | Meaning |
|---|---|
| New, on lines the PR added | The baseline and the line rule agree |
| **New, on lines the PR didn't touch** | Security doesn't count these. Read them first |
| **Already on the base, on lines the PR added** | Security counts these; the PR moved or edited a line that already had the finding |
| Already on the base, elsewhere | Both agree it's old |
| Fixed | On the base, gone at the head |

Each finding gets the severity Security would give it.

## How results are matched

A head result and a base result must have the same tool, the same rule and the same file (after renames). Then, strongest first:

1. **Fingerprint.** They share fingerprint keys (`partialFingerprints` or `fingerprints`, such as CodeQL's `primaryLocationLineHash`) and agree on every shared key.
2. **Location.** The base result's line, moved through the diff, is the head result's line.
3. **Message.** Same message text. This catches a finding whose line the PR edited.

Each base result matches at most one head result, in a fixed order, so the same reports always give the same answer.

## Checking the evidence

Each report is checked for the commit it says it scanned (`runs[].versionControlProvenance[].revisionId`, a standard SARIF field that some scanners fill in and that the trusted job can add):

| Revision | Meaning |
|---|---|
| `match` | The report names exactly its commit (an abbreviation of 7 or more characters is accepted) |
| `mismatch` | It names another commit, for example a stale scan of an earlier push |
| `not-stated` | It doesn't say |

Mismatches, missing revisions, scanners that ran on one side only and scanner versions that differ are listed under *Check the evidence*. A tool that only the head ran isn't compared, so its findings aren't called new. `--require-revision` makes the command exit 1 unless every report states its own commit, for a trusted job that wants to stop on stale evidence. It is off by default.

Exit codes: 0 compared, 1 a report isn't shown to be a scan of its commit (only with `--require-revision`), 2 a report is missing or unreadable.

## Limits

- **The base scan must come from the same trusted job**, with the same pinned scanner and rules. Different rules make every difference look like the PR's.
- **Matching without fingerprints is a heuristic.** A finding whose line the PR edited and whose message changed shows as one new and one fixed.
- **Not scored.** Making Security count by baseline would change a locked spec; that needs a new spec version and a proof that it does better. See [the design record](design/2026-12-21-sarif-baseline.md).
