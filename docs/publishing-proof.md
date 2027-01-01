# Publishing the proof

Forge's claim is that its scores flag the PRs that later go bad better than simply flagging
the largest PRs. The **Proof replay** workflow tests that claim on public history and writes
a report that is published as it comes out, flattering or not.

## Running it

Actions → **Proof replay** → *Run workflow* (manual only; it never runs on pull requests).

1. **Replay**: one job per Tier A repository and shard (11 repos × 3 shards). Each clones the
   repository with full history and runs
   `forge replay --controls-per-positive 10 --runs 2 --jobs $(nproc) --shard I/3` on the static
   dimensions (Risk, Breaks, Complexity, Scope, Maintainability, Reusability, Readability,
   Structure). Compliance and Security are left out: they need each repo's toolchain and
   evidence, and the replay never builds or runs the target's code. Each job uploads its rows,
   including a partial file if it times out.
2. **Report**: pools every shard with `forge proof-report` and appends `forge proof-coverage`,
   which lists planned versus scored PRs per repository so a missing shard is visible. The
   report goes to the run summary, the job log and the `proof` artifact.

The workflow has read-only permissions and uses no secrets. On a public repository the
runners are free; a full run takes roughly one to three hours of wall time.

## What the report says

| Section | What it shows |
|---|---|
| Does each dimension beat "flag the largest PRs"? | Per dimension: AUC, PR size's AUC on the same PRs, the lift and its paired-bootstrap 95% interval, and a verdict |
| Per repository | PRs replayed, the PRs they stand for, positives, catch rate, review load, Risk and size AUC |
| Pooled | The full backtest table for L1 + L2, then for any label |
| Calibration proposal | `forge calibrate` on the same rows: fitted on the oldest 60%, evaluated once on the newest 20% |
| Coverage | Planned versus scored PRs per repository |

A dimension's verdict is **gating** only if it is measured on at least 30 positives, its AUC
beats size's by at least 0.05, and the 95% interval of the lift is above zero; otherwise it is
**informational**, with the reason. (A local trial on pallets/flask alone had 2 positives: two
dimensions looked far better than size with intervals above zero, which is exactly the noise
the 30-positive floor is there to stop.) The verdicts are also
written to `dimension-verdicts.json`, for the policy that will keep informational dimensions
from gating.

Scores are Forge's current ones, not fitted to these PRs; the calibration section shows what a
fit would change, separately.

## Publishing

Copy `proof.md` from the run's `proof` artifact to `docs/proof/<date>.md` in a PR, link it from
the README's status section, and keep earlier reports: each run is a dated record, and a worse
result replaces nothing.
