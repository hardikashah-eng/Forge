---
id: security
version: 1
title: Security
direction: lower_is_better
method: penalty
evidence_env: FORGE_SARIF
points:
  critical: 40
  high: 25
  medium: 10
  low: 2
severity_thresholds:
  critical: 9.0
  high: 7.0
  medium: 4.0
level_severity:
  error: high
  warning: medium
  note: low
  none: low
block_severities: [critical, high]
review_severities: [medium]
aggregate: sum
---

# Security v1

**What it measures:** security and dependency findings that the PR *adds*, as reported by scanners the trusted CI already runs: Semgrep, CodeQL, osv-scanner, Trivy or any other tool that writes [SARIF 2.1.0](https://docs.oasis-open.org/sarif/sarif/v2.1.0/sarif-v2.1.0.html). Lower is better. Forge runs no scanner and makes no network call; it reads the reports, so the score depends only on the two revisions and the report files.

## Evidence

The SARIF files are named in the `FORGE_SARIF` environment variable (several paths separated by the platform's path separator), or with `forge score --sarif`. They must come from a job the PR can't influence: a scanner run by the trusted gate on the PR's code with the default branch's pinned scanner version and rules. A report produced by the PR's own workflow proves nothing, because the PR could change it.

With no SARIF evidence the score is *not measured* (n/a), listed as incomplete, and the gate passes. When a report is named but is missing or can't be read, the score is also not measured, but the gate fails closed: it takes the policy's `on_check_error` level (block by default), because evidence that was meant to be there and isn't must never pass silently.

The SHA-256 of every report is recorded on the result, so it is part of the scorecard's fingerprint.

## Which findings count

A result counts when its first location is a file the PR changed and its region (start line to end line, or the start line alone) overlaps lines the PR added or modified at the head. Findings on lines the PR didn't touch are pre-existing: they are counted and shown, but don't score. File paths are matched after removing a `file://` prefix and a leading `./`; an absolute path matches a changed file it ends with.

## Severity

Each counted finding gets one severity:

1. A numeric `security-severity` property (on the result, or on its rule; CodeQL and osv-scanner set it): **critical** at 9.0 or more, **high** at 7.0, **medium** at 4.0, otherwise **low**.
2. Otherwise the SARIF `level` (on the result, or the rule's default, or `warning`): `error` → high, `warning` → medium, `note` and `none` → low.

## Score

```text
Security = min(100, Σ points[severity])   with critical 40, high 25, medium 10, low 2
```

Integer arithmetic; no rounding needed. With evidence and no counted finding, the score is 0.

## Gate

- **Block** when any counted finding is critical or high.
- **Review** when any counted finding is medium.
- Otherwise pass.

## Aggregation across repos

Points are added up over every member of a change set, then capped at 100.
