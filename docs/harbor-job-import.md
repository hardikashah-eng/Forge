# Import a finished Harbor job

Slice 4 of the [repo benchmark design](design/2026-12-24-repo-benchmarks.md). A team that has
already run agents with Harbor on Repo2Bench tasks from its own repository can have Forge judge
those results without running any agent again.

```sh
forge bench import --format harbor ../jobs/2026-12-30 \
  --dataset ../dataset --repo ../my-project --out /tmp/imported
```

- `JOB` is a Harbor job directory: one folder per trial, each with Harbor's `result.json` and
  the `/app` workspace collected as an artifact (`artifacts/manifest.json`, `artifacts/app`).
- `--dataset` is the Repo2Bench directory the job ran. A trial's `task_name` is the name of its
  task folder there, and that folder's `task.toml` names the commit it reproduces.
- `--out` must be a new directory. An import is never resumed; import again into a fresh one.
- `--agents` is optional. Given, it must name exactly the job's agents, in the order the report
  compares them (the first is the baseline of the paired differences).

The tasks are checked the same way `forge bench import --format repo2bench` checks them: each
commit must be in the local first-parent history with the stated parent, and its tests must fail
before the fix and pass after it, in Forge's own container with no network. Docker is needed for
that check and for the re-judging; Harbor is not.

## What Forge decides, and what it only reports

Every trial is **re-judged**. Forge copies the recorded workspace into a clean checkout of the
task's base commit, writes the patch (`candidate.patch`, with added and deleted files), puts the
hidden tests back only after the patch is taken, runs them in its sandbox, and scores the patch
with the base commit's policy (`scorecard.json`). Pass@1, Mergeable@1 and cost per approved task
come from that, as in [harbor-benchmarks.md](harbor-benchmarks.md).

Harbor's own verifier result is kept in each trial as `reported.verifier` and decides nothing.
So are Harbor's token counts and cost (`reported`); the cost counts toward cost per approved
task, and a missing cost makes the agent's total unknown, never $0.

| Recorded | Becomes |
|---|---|
| A trial with a complete `/app` artifact | A judged trial: passed or not, approved or not |
| A trial whose workspace is unchanged | A judged trial that changed nothing: never approved |
| A trial with an exception, or no complete, link-free `/app` artifact | **Incomplete** (`error`): never a pass and never a failure |
| An eligible task an agent has no trial for | **Incomplete** for that agent, so every agent is measured on every task |
| A trial of a task that isn't in the dataset, or that failed the task check | Listed under `excluded_trials` with the reason |
| Two trials with the same Harbor ID | The import is refused |

Repeated trials of one task by one agent are numbered by Harbor's `started_at`, then by ID, so
attempt 1 is the first one Harbor started.

## Limits

- Forge did not run these agents, so it cannot say what isolation they had. Every imported trial
  records `isolation: "unknown: recorded by Harbor, not by Forge"`, and the report says the
  results can't qualify an agent on their own. Use `forge agent compare` for runs Forge controls.
- Only repository-backed Repo2Bench tasks with matching commits are supported, as for the
  Repo2Bench import. Synthetic tasks and arbitrary Harbor packages are not.
- Agents are named `name` or `name=provider/model` from Harbor's `agent_info`.
- Nothing from an import enters a PR scorecard, its fingerprint, the registry or the merge gate.
