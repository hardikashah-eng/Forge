# Auto-approval agreement: `forge agreement`

Before a team lets Forge approve PRs (`auto_approve.mode: approve`), it runs auto-approval in
`dry_run` and checks that Forge's decisions match what its reviewers did and what happened
after merge. `forge agreement` does that check on a repository's merged PRs. It is read-only:
it posts nothing, approves nothing and changes no setting.

```bash
export GITHUB_TOKEN=...            # read access to the repository's PRs
git clone https://github.com/OWNER/REPO repo   # full history, for the outcome ledger
forge agreement repo --repository OWNER/REPO --limit 200 --save-history agreement.jsonl
```

## How each PR is graded

Every scorecard Forge posts with auto-approval on records its decision in a hidden tag
(`<!-- forge-auto-approval qualifies=true mode=dry_run -->`). Forge updates one scorecard per
PR on every push, so the tag holds the decision on the PR's last scored commit.

| | Nothing went wrong | Changes requested, or reverted |
|---|---|---|
| **Forge would approve** | correct approval | wrong approval |
| **Forge held it** | unnecessary hold | correct hold |

- **Changes requested**: a reviewer other than the PR's author, and not a bot, submitted
  *Request changes* (the same rule as the [R1 review label](review-label.md)). Forge's own
  approving reviews don't count.
- **Reverted**: the merged PR is reverted or tied to a regression in the
  [outcome ledger](outcome-labels.md) (L1 or L2), read from the clone you pass.

**Agreement** is correct approvals plus correct holds over every graded decision. The report
also gives the **revert rate of PRs Forge would approve**, and lists every wrong approval by
PR number with the reason.

## What isn't graded

These are listed under *Not graded* with a count per reason, never counted as agreement:

| Reason | Why |
|---|---|
| no recorded auto-approval decision | auto-approval was off, or the PR merged before it was turned on |
| merged inside the outcome window | it may still be reverted (`--window-days`, 180 by default); a PR a reviewer sent back is graded anyway, since that is already known |
| merge commit not in the clone's history | the clone is shallow or behind, or the PR was rebase-merged |
| no merge commit | GitHub reports none |

## Trusting the recorded decision

Anyone can write a comment that looks like a scorecard. Only a comment that starts with
Forge's scorecard marker **and** was posted by a bot account (`github-actions[bot]` or a
GitHub App) counts, and only a tag at the start of a line among the notes `forge post` writes
above the scorecard's first heading. Nothing below that heading counts (findings, file paths
and anything else the PR can put there), nor does a quoted or mid-line tag. If your gate posts with a person's token, name that
account with `--poster LOGIN`; then only that account's comments count.

## Reproducing a report

`--save-history FILE` writes what was fetched, one JSON line per PR
(`pr`, `sha`, `qualified`, `mode`, `changes_requested`). `--history FILE` grades such a file
again with no token and no network. The same history and the same clone give the same report,
in the same order, every time. `--json` prints the report as JSON.

## Options

| Option | Default | |
|---|---|---|
| `repo` (positional) | | a local clone with full history |
| `--repository OWNER/REPO` | required | the GitHub repository |
| `--limit N` | 200 | most recently updated merged PRs to check |
| `--window-days N` | 180 | days after merge before an outcome counts as known |
| `--poster LOGIN` | bot accounts | the account Forge posts scorecards as |
| `--history FILE` | | grade a saved history; fetch nothing |
| `--save-history FILE` | | write the fetched history |
| `--json` | | JSON instead of Markdown |

Exit code 0 when the report was produced, 2 when it couldn't run (no token, a GitHub error, an
unreadable history file, a folder that isn't a clone, a bad option).

## Not yet

- The automatic stop: falling back to `dry_run` when the revert rate of approved PRs passes a
  policy limit (backlog FRG-32) will read this report's numbers.
- An MCP tool for the report.
