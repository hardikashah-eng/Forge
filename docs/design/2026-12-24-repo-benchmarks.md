# Repo benchmarks: one Forge command qualifies and compares agents on your own repository

Status: **proposed** (roadmap step 2b, new). December 24, 2026.

Sources: the two engineering-strategy proposals of December 24, *One Forge command to run Harbor* (Forge / Harbor integration proposal) and *Forge and Repo2Bench* (architecture and implementation guide). This document turns them into Forge's plan: what Forge adopts, where each piece goes in this repository, what changes from the proposals and why, and the order to build it in.

Nothing here changes a locked spec, a PR score or a fingerprint.

## The direction in one paragraph

Forge becomes the one place a team qualifies and compares coding agents **on its own repository**. A developer picks the repo, the agents and a budget. Forge finds or mines the tasks, runs every agent in an isolated sandbox, captures each patch, judges it with the same scorecard and policy the PR gate uses, and explains which agent produces changes the team would accept, at what cost and how reliably. [Harbor](https://github.com/harbor-framework/harbor) is a replaceable execution backend. Repo2Bench is one source of tasks, next to Forge's own mined suites and hand-written cases. Forge's native runner stays. A benchmark result never changes who may merge: approval is still the reviewed registry PR.

## Why

- **Public leaderboards don't rank agents on your code.** In the Repo2Bench case study, a configuration ranked sixth on a public benchmark placed first on 20 held-out tasks from two Python repos. With 20 tasks, one success moves the score five points, so a ranking needs intervals and paired comparison, not one number.
- **"Tests pass" isn't "mergeable".** A patch can pass the hidden test and still weaken another test, disable a CI job, break a rule or touch twenty unrelated files. Benchmarks report the first. Forge already measures the rest and is the only layer that does it deterministically.
- **Forge already has most of the native side.** It has `forge agent qualify` (base commit with later history removed, sandbox user, no network, metering proxy, hidden checks copied in after the agent exits, sealed and signed report), `forge suite-mine` (merged PRs whose tests fail before the fix and pass with it, with flaky, clock and network tests dropped and the footprint recorded), the append-only registry, `forge agent compare` (open PR #118: composite, cost frontier, bootstrap ranks) and outcome labels. What's missing is the workflow around them: other runners, other task sources, the acceptance metric, and one command.

## What Forge adopts

| From the proposals | Forge's form | Where |
|---|---|---|
| Mergeable@1: first attempts that pass the task **and** get a Forge PASS, over all assigned tasks. REVIEW, execution errors and missing evidence are reported separately and never count as approvals | The headline of every qualification and comparison report, beside Pass@1 | `src/forge/bench/metrics.py` |
| Cost per approved solution: all inference spend, retries and failures included, over distinct tasks approved within the attempt budget. Undefined with zero approvals | Next to Mergeable@1. A missing price is reported as unknown and suppresses the cost ranking, never counted as $0 | `src/forge/bench/metrics.py` |
| One evidence contract: task, configuration, attempt, execution and decision, with a unique trial ID | A versioned trial record that every runner and importer writes. A duplicate trial ID is refused, so usage is never billed twice. Measured and reported tokens are kept apart, as `qualify` already does | `src/forge/bench/trial.py` |
| A small execution interface: `validate`, `prepare`, `execute`, `collect`, `cleanup` | `ExecutionRunner` protocol. `NativeRunner` wraps today's `qualify.run_case`. `HarborRunner` translates a Forge plan into a Harbor job | `src/forge/execution/` |
| Repo2Bench as a task source | An importer that turns validated Repo2Bench tasks into a locked Forge suite version, re-checked with suite-mine's rules (fail before, pass with the fix, no later history) | `src/forge/bench/repo2bench.py` |
| Benchmark blind spots: every in-scope merged PR maps to a task or an exclusion reason | A coverage report: workload share against benchmark share per category, language and subsystem. A category with no tasks can't receive an approval recommendation | `src/forge/bench/coverage.py` |
| Unreliable upgrades: pinned configurations, repeated trials, paired candidate-minus-baseline intervals | Extends #118's bootstrap to paired tasks with their repeats resampled together, and flags inconclusive differences | `src/forge/bench/compare.py` |
| Requalification triggers: model, harness, prompt, tool or policy change | A configuration hash in the registry entry. A changed hash requests requalification, and the previous approved configuration stays available for rollback | registry (small shared change, own PR) |
| `.forge/benchmark.yaml`, plan before spending, short dataset disclosed | `forge bench plan` prints attempts × trials × agents and the estimate against the cap before any paid call. If discovery finds 42 eligible tasks of 50 asked for, it says so and never duplicates tasks | `src/forge/commands/bench.py` |
| MCP tools: `discover_benchmarks`, `prepare_benchmark`, `estimate_benchmark_cost`, `run_benchmark`, `get_qualification_report`, `requalify_agent` (`compare_agents` exists) | One new module, picked up by the tool-list test | `src/forge/mcp_tools/bench.py` |
| One command: `forge agent compare --agents claude-code,codex,gemini-cli --repo . --budget 100` | The last slice. It composes the others and adds nothing of its own | `src/forge/commands/bench.py` |

## What changes from the proposals, and why

1. **`src/forge/execution/`, not `runners/`.** `src/forge/runners/` already holds the language check runners (ruff, tsc, clippy…). Execution runners get their own package so neither has to be renamed.
2. **Import before execute.** Following the Repo2Bench guide, the first Harbor slice is a **read-only importer** of completed Harbor jobs. The Harbor runner comes after it. That proves the evidence contract on real output before Forge drives anything, and it keeps Forge working when Harbor isn't installed.
3. **Forge re-judges, it never trusts the runner's verdict.** Each imported or executed trial is rebuilt in a clean checkout from its base commit and patch, its tests run in Forge's sandbox, and the patch is scored with the trusted policy revision. Harbor's reward stays in the record as *reported*. That gives the same patch the same decision on every machine: `forge bench rejudge` reproduces it, which is the determinism contract applied to qualification.
4. **Agent runs stay out of PR scoring.** Agent behaviour isn't deterministic, so nothing from a benchmark enters a PR scorecard or its fingerprint. Benchmarks feed the qualification report and the registry evidence only.
5. **Isolation is recorded and enforced.** A suite states the isolation it needs (today the native sandbox: an unprivileged user and no network). A runner records the isolation it actually gave. A run whose isolation falls short is **blocked**, never silently relaxed. A remote environment receives private code only with an explicit `--allow-remote` and an authorized credential.
6. **Optional and pinned.** Harbor (Python ≥ 3.12, which Forge already requires) and Repo2Bench go in an optional `forge[bench]` extra at pinned versions. Plain `pip install forge` and the native runner work without them. Repo2Bench is a community project with no vendor support, so it's an importer and never a dependency of `forge suite-mine`.
7. **Mergeable@1 joins #118's composite.** #118 ranks by pass rate × mean quality. Mergeable@1 is binary and uses the same PASS the gate uses, so it's easier to defend. It becomes the headline, and the composite stays as a secondary column. *Decision for Hardik, below.*
8. **Claims stay honest.** The numbers in both proposals are illustrative. Whether a Forge PASS predicts fewer regressions or less review is still roadmap step 2's job (outcomes, backtest, shadow mode). Reports say "accepted by Forge's policy", not "will not regress".

## Build order

Each slice is one PR of a day or less, in new modules, so slices merge in any order unless marked.

| # | Slice | Done when (acceptance test) |
|---|---|---|
| 1 | **Trial record and evidence contract** (`bench/trial.py`) | Importing a passing patch twice, a failing patch once and a trial with a missing diff gives three records: one approval, one failure, one incomplete. The duplicate is refused |
| 2 | **Mergeable@1 and cost per approved solution** (`bench/metrics.py`, shown in qualification reports) | 10 tasks with 8 first-attempt test passes, one BLOCK and one REVIEW among them, report 80% Pass@1 and 60% Mergeable@1. At $12 total spend and no retries, $2 per approval. An unknown price reports cost as unknown |
| 3 | **Execution interface and native runner** (`execution/base.py`, `execution/native.py`) | Every existing qualification test passes through `NativeRunner` unchanged. An interrupted trial resumed by trial ID counts usage once, and cleanup runs even when scoring fails |
| 4 | **Harbor importer** (`forge bench import --format harbor <job-dir>`) | A recorded Harbor job becomes trial records, each re-judged in a clean checkout. A trial with no patch is incomplete, never a failure or a pass |
| 5 | **Repo2Bench importer** (`forge bench import --format repo2bench <dataset>`) | Validated tasks become a locked suite version. Each is re-checked: its test fails at the base and passes with the reference fix, and the agent can't reach the fix through git history (with a test). Exclusions are recorded with their reason |
| 6 | **Coverage report** (`forge bench coverage`) | Every in-scope merged PR maps to a task or an exclusion reason. A deliberately omitted category shows its workload share against 0% of tasks and can't get an approval recommendation |
| 7 | **Harbor runner** (`execution/harbor.py`, `forge[bench]` extra: the `pyproject.toml` change goes in its own small PR) | One Harbor task runs end to end through Forge with local Docker. The patch is captured before the grader touches the workspace, including new and deleted files. The isolation is recorded, and a shortfall blocks the run |
| 8 | **Plan, budget and resume** (`.forge/benchmark.yaml`, `forge bench plan`) | 50 tasks × 3 agents × 3 trials is planned as 450 attempts and checked against the cap before launch. A 42-task dataset is disclosed. An interrupted job resumes only incomplete trials |
| 9 | **Paired comparison and requalification** (after #118) | Candidate minus baseline per task, with a 95% interval from resampling tasks with their repeats. A fixture with steady baseline passes and alternating candidate failures shows the instability in its subsystem. Changing only the tool configuration makes the registry request requalification |
| 10 | **MCP tools** (`mcp_tools/bench.py`) | "Compare Codex and Claude Code on the last 30 eligible changes; spend at most $50" runs through MCP alone and returns a report and a recommendation, not a registry write |
| 11 | **One command** (`forge agent compare --agents … --repo . --budget …`, preflight in `forge doctor` once #64 merges) | On a prepared machine: no manual Harbor or Repo2Bench command, no required config file, the first sample evaluation in under 5 minutes, and every decision carries its full evidence |

Later, P2:

- **Harness² tuning under policy.** Training-task feedback only, with mandatory checks as constraints and a frozen candidate evaluated on held-out tasks. Acceptance: a candidate that saves money by skipping a mandatory check can't qualify, and no held-out evidence reaches the optimizer.
- **A managed remote runner**, only if Harbor's providers aren't enough.
- **The qualification dashboard** (approval scope, evidence, history, expiry), with step 9's dashboard.

## Risks the slices handle

| Risk | Handled by |
|---|---|
| Build or test discovery fails on a layout | Slice 5 records it as an exclusion. Unsupported stacks get a reviewed template, never a guess |
| Candidate patch missing | Slices 1, 4, 7: the trial is incomplete, and grading never runs on a reconstructed guess |
| Conflicting token and cost totals | Slice 1: measured and reported tokens are kept separately. Slice 2: an unknown price is never $0 |
| Runners give different isolation | Slice 7: actual isolation is recorded, and a shortfall blocks qualification |
| Historical tests are sparse | Slice 6: the gap is shown, and native no-op and regression cases fill it |
| An agent version changes | Slice 9: the configuration hash requests requalification |

## Decisions for Hardik

1. **Order.** This plan puts step 2b right after JavaScript (2a), ahead of risk profiling (3) through cross-repo (9), so the nightly build takes these slices next. Should agent benchmarks wait behind any of those steps?
2. **Headline metric.** Mergeable@1 as the headline, with #118's composite (pass rate × mean quality) secondary?
3. **Pilot repository.** Which repo for the first end-to-end run (slice 7)? It needs Python and pytest and at least 30 eligible merged PRs.
4. **Remote execution.** Is sending private code to a hosted sandbox (Daytona, Modal…) ever allowed, or local Docker only?
