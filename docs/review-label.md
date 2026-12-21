# Review label: sent back by a reviewer (R1)

The [proof report](publishing-proof.md) judges Forge's scores against reverts and regressions
(L1 + L2). Those are rare: 0.33% of merged PRs in the December 19 pilot, so each repository has
only a handful. The December 20 run found that no dimension beats "flag the largest PRs" on them.

R1 asks a different, far more common question: **did a reviewer send this PR back?**

| Label | When | Confidence | Needs |
|---|---|---|---|
| **R1 changes requested** | A reviewer submitted *Request changes*, or reviewed the PR at two or more head commits (looked again after a push) | medium | review history |

The PR's author and bots don't count as reviewers.

R1 is its own label set. It never enters the L1 + L2 headline or `positive_any`, and it never
changes a dimension's gating verdict or `dimension-verdicts.json`. It answers whether a score
points at PRs that review found something in. That is closer to what a gate is for, but not the
same as whether the PR later broke.

## Fetching review history

```sh
GITHUB_TOKEN=… forge review-history owner/repo --limit 2000 --out review-history.jsonl
forge outcomes . --review-history review-history.jsonl --positives
forge replay . --review-history review-history.jsonl --out proof/<repo>
forge proof-report proof/*/backtest.jsonl --out proof
```

`forge review-history` reads the `--limit` most recently updated merged PRs and their reviews
through the GitHub REST API, and writes one JSON line per PR, keyed by its merge commit:

```json
{"sha": "<merge commit>", "pr": 812, "changes_requested": true, "review_rounds": 2}
```

History from another platform can be written in the same shape. Once fetched, labelling stays
offline and reproducible.

## In the proof report

Backtest rows gain `positive_review` (false on rows written before this label, so old files
still load). When any row has it, `forge proof-report` adds a section *Against review: sent back
by a reviewer (R1)*: each dimension's AUC against PR size's on R1, with the same bootstrap
interval and the verdict it *would* get. The section is for comparison only.

## Limits

- Review habits differ by repository: some always request changes, some never do. Compare
  dimensions within the pooled report, not repositories against each other.
- Squash-merged and rebased PRs are matched by `merge_commit_sha`; a PR merged outside GitHub
  has no record and is simply unlabelled.
- The replay's case-control sample is still drawn around L1 + L2, so R1 positives are those
  that happen to fall in the sample, weighted like every other row.
