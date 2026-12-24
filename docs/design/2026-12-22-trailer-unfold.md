# Read folded trailer values as one line

Status: **built**. December 22, 2026.

## Problem

Forge reads its commit trailers (`Forge-Breaks`, `Forge-Test-Change`, `Forge-Scope`) with
`git log --format=%(trailers:key=…,valueonly,…)`. Without git's `unfold` option, a value
written over several lines keeps its line break and indent. Git's own trailer rules allow
this ("folding": a continuation line starts with whitespace), and long reasons are folded
by editors that wrap at 72 columns.

The newline then lands in a dimension's reason. The scorecard comment puts reasons in a
Markdown table cell, so one folded `Forge-Breaks` value splits the Breaks row in two and
GitHub renders the rest of the row as plain text:

```text
| Breaks | 25 | lower | ⚠️ REVIEW | 1 break(s) with callers in this repo; declared: parse needs strict=,
  callers are updated in the same PR |
```

`Forge-Test-Change` values had the same problem in the Compliance verdict
(`test_changes_declared`, its gate reason) and in the `check_tests` MCP tool's `declared`
list, which parses trailers separately.

## Fix

Add `unfold` to both trailer reads (`Context.trailers` and `check_tests`). Git then joins
the continuation lines with one space, the way `git interpret-trailers` reads them.

Already correct on `main`, and now pinned by tests: keys match case-insensitively (git's
rule), and only the last paragraph's trailers count. Comment lines (`#`) are stripped by
`git commit` before the message is stored, so they never reach `git log`.

## What can move

- **Scores and gates:** none. Whether a trailer is present doesn't change; only its text.
- **Reasons and reports:** the Breaks reason and the Compliance test-bypass reason show a
  folded value on one line, so the scorecard table stays intact.
- **Fingerprints:** a Compliance verdict hashes `test_changes_declared`, so a PR with a
  folded `Forge-Test-Change` value gets a new fingerprint once. A `Forge-Approve` naming
  the old fingerprint must be renewed. PRs without folded values are unaffected.
- **Scope:** declared globs are split on commas and stripped, so folding between globs
  already worked. A glob broken across lines matched nothing before and still doesn't.

## Trade-offs and limits

- The fix is at the source, not in the table renderer. Other reasons with a newline (from
  custom dimensions, say) could still split a row; escaping newlines in
  `report.scorecard_markdown` is a separate, small follow-up.
- `unfold` needs git 2.15 or later; `valueonly` and `separator` already need newer.
