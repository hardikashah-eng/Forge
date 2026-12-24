# Outcome labels: broke main and fixed forward

`forge outcomes` labels each merged PR from what happened after it merged
([validation-plan.md §2](validation-plan.md#2-ground-truth-what-counts-as-a-regression)).
L1 (reverted) and L2 (regression-linked) are the headline labels. Two more labels add
positives for repos that rarely revert:

| Label | When | Confidence | Needs |
|---|---|---|---|
| **L4 broke main** | CI on the default branch was green before the merge and red after it, and a PR before CI was green again touched the same files (within 7 days) | medium | CI history |
| **FF fixed forward** | a PR titled as a fix changes lines that `git blame` traces to this PR, within `--fixed-forward-days` (default 7) | medium | git only |

Both count in `positive_any` (the robustness label set, with L3 SZZ), never in the headline.
Fixed forward is on by default and is computed whether or not SZZ runs; `--fixed-forward-days 0`
turns it off. It matters most for agent-built repos: in the December 19 pilot, the owner's repos
had no reverts at all, because the next PR repairs what the last one broke.

## CI history for L4

```sh
GITHUB_TOKEN=… forge ci-history owner/repo --branch main --out ci-history.jsonl
forge outcomes . --ci-history ci-history.jsonl --positives
```

`forge ci-history` reads GitHub Actions runs triggered by pushes to the branch (100 per page,
`--pages` pages, newest first) and keeps one result per commit: `failure` if any run failed or
timed out, otherwise `success` if any run succeeded; cancelled and skipped runs are ignored.
`--workflow CI` restricts it to one workflow, which avoids counting flaky side workflows. The
file is plain JSON lines (`{"sha": …, "ci": "success" | "failure"}`), so history from another
CI system can be written in the same shape. GitHub lists at most 1,000 runs for a query filtered
by branch or event, so when the listing stops at 1,000, `forge ci-history` asks again for runs
created at or before the oldest it has read; `--pages` still caps the total number of requests.

A PR only gets L4 when it turned main red: a PR merged while main was already red isn't
blamed, and neither is one whose files the repairing PR didn't touch.

MCP: `label_outcomes` takes `fixed_forward_days` and `ci_history_path`.
