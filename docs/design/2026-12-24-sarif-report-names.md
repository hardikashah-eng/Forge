# Security evidence: same-named SARIF reports and reports named twice

Date: 2026-12-24 · Status: proposed · Dimension: Security (`src/forge/dimensions/security.py`)

## Problem

The Security spec says: "The SHA-256 of every report is recorded on the result, so it is
part of the scorecard's fingerprint." On `main`, `Security._load` keyed the hashes by the
report's base name. CI jobs often write `results.sarif` from several scanners into their own
folders (`codeql/results.sarif`, `semgrep/results.sarif`). With two such reports:

- only the last report's hash was kept in `extra["sarif_sha256"]`, so the other report could
  change (same findings, different bytes) without changing the scorecard fingerprint;
- a "missing" or "can't be read" message said `results.sarif` without saying which one.

Findings were not lost: both reports' findings were read and counted.

A second, related defect: a report named twice in `FORGE_SARIF` (for example when two CI
steps both append the same path) was read twice, so every new finding counted twice and the
Security score doubled (10 became 20 for one medium finding).

## Change

A private helper `_labels(reports)` gives each distinct report (by absolute path) one label:
its shortest trailing path that no other named report shares. A report whose base name is
unique keeps its base name, so existing fingerprints for such setups don't change. `_load`
reads each distinct report once, records its hash under the label, and uses the label in
its incomplete messages.

## Trade-offs and assumptions

- Labels stay relative trailing paths, not absolute paths, so a fingerprint doesn't depend
  on the CI runner's working folder. Two runs that name the same reports from different
  folders get the same labels as long as the trailing folders match.
- Identity is the absolute path (`os.path.abspath`), not the resolved path: a symlink and
  its target named together are still read twice. Resolving would touch the filesystem for
  reports that may be missing.
- Scorecards whose reports shared a base name, or that named a report twice, get a new
  fingerprint and (for the duplicate case) a lower, correct Security score.

## Tests

`tests/test_security_report_names.py`: five cases fail on `main` (hash per same-named
report, fingerprint changes when either report changes, report named twice counted once,
missing report named by its folder, label helper); one guards that unique names keep
their base name (passes on `main` too).
