# Shadow mode and verdict feedback

Before Forge blocks anything in a repository, run it in **shadow mode**: it scores and posts every PR exactly as it would when enforcing, records its verdict, and never holds or fails the PR. After a few weeks, compare what it said with what actually happened.

```yaml
# .forge/policy.yaml on the default branch
gate:
  mode: shadow        # enforce (default) | shadow
```

In shadow mode the **Forge compliance gate** status is always green, and its text keeps the real verdict (`Forge (shadow): Forge: BLOCK`). The scorecard says the verdict isn't enforced.

## The verdict record

Every scorecard Forge posts on GitHub, in either mode, carries a hidden record of its verdict and the commit it judged, and a **Disagree with this verdict?** link. The link opens a new issue, pre-filled with the PR, the commit and the verdict, and labelled `forge-feedback`, so a reviewer who thinks Forge got it wrong can say so in one click.

## The report

```sh
forge shadow-report path/to/clone --repository owner/repo --limit 200
```

For each recently merged PR with a recorded verdict whose outcome is known (merged at least `--window-days` ago, default 180), it compares the verdict with the [outcome ledger](validation-plan.md#7-build-and-schedule): was the PR later reverted or named as a regression's cause? It prints the same metrics as `forge backtest` (catch rate, review load, precision, PRs reviewed per regression caught, lift over "flag the largest PRs" and over "flag the most-churned") and lists the `forge-feedback` issues people filed. Each PR's size and churn are measured in the local clone as `forge backtest` measures them (its merge commit against its first parent), because GitHub's PR list doesn't carry additions, deletions or changed files.

Use it to decide when to turn enforcement on: the catch rate you'd get, at the review load you'd pay, and where people disagreed.
