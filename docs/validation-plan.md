# Validation plan: calibrate on real PRs and count the regressions Forge would have caught

Status: **plan, not started** (P0). It replaces roadmap days 61–75 and moves them up.

Two questions, answered on PRs that have already merged, in public repos and in the owner's own repos:

1. **Calibration.** What should each dimension's anchors, weights and gate thresholds be, so that a worse score really means a higher chance of a regression, and does so better than a simple size baseline?
2. **Backtest.** Had Forge been gating these repos, how many of the PRs that later caused a regression, revert or follow-up fix would it have sent to review or blocked before merge, and at what review cost?
3. **Agent qualification.** The same labelled history becomes a suite of known regressions, improvements and no-ops that every new agent must pass before onboarding (section 8).

Nothing here changes a locked spec. Calibrated weights become **new spec versions** (`risk.v2.md`, …). They are adopted through a reviewed PR, only after they beat the current versions on a held-out test set.

---

## 1. Data

### Repositories

| Tier | Repos | Why | Use |
|---|---|---|---|
| A: public, multi-language | ~12 repos, 2–3 per language. Candidates: **Python** pallets/flask, pallets/click, encode/httpx, Textualize/rich, pydantic/pydantic; **Go** cli/cli, spf13/cobra; **Rust** astral-sh/ruff, tokio-rs/tokio; **TypeScript** vitejs/vite, colinhacks/zod; **C++** fmtlib/fmt, nlohmann/json | Long PR history, PR-based workflow, issue labels and linked fixes | Calibration and backtest |
| B: the owner's GitHub repos | hardikashah-eng/AgentMesh, agent-tracer, AIInfraTools, earnest-agent-pay, LatticeReplay, Farm, forge, … | Mostly **agent-written** PRs, which is Forge's target population | Backtest slice "agent PRs"; not enough positives to fit weights alone |
| C: work repos (optional) | Bitbucket repos, run on-premises only | Real target codebases (C++, safety-critical) | Only if approved; data stays on-prem |

Tier A repos are **pooled**: one calibration over all of them, with a language term (section 4). A repo needs at least 300 merged PRs in the window to be included; it doesn't need positives of its own.

**Pilot, December 19.** `forge outcomes` on 11 Tier A repos (39,282 merged PRs, labels from git alone) found 128 reverted or regression-linked PRs, 0.33%. The most in one repo was 22 (tokio-rs/tokio), so the original rule (at least 30 positives per repo) would have kept none. Scoring runs at about 2.5 Python PRs and 0.3 Go PRs a minute on 2 cores, so replaying every PR to reach enough positives would take about 100 hours. Hence pooling and the case-control replay (section 3).

Tier B repos are weeks old and fix forward rather than revert: they are judged in shadow mode ([shadow-mode.md](shadow-mode.md)) with the fixed-forward label and *Disagree* feedback, not by a backtest. Repos written mostly in JavaScript wait for roadmap step 2a.

### Window and size

- PRs merged between **24 and 6 months before the data cutoff**. The last 6 months are excluded, because their regressions may not have been found yet (right-censoring).
- Target: **every L1 + L2 PR** in the pooled window (about 130 today, more as repos are added) and **≥ 1,000 replayed PRs** in total, at least a third of them non-Python.

## 2. Ground truth: what counts as a regression

Every label keeps its provenance: source, link and confidence. Results are reported for each confidence level separately and combined.

| Label | How it's found | Confidence |
|---|---|---|
| **L1 Reverted** | A later commit or PR that reverts it (`Revert "…"`, `This reverts commit <sha>`, GitHub's revert PRs), within 180 days | High |
| **L2 Regression-linked** | An issue labelled regression or bug, or a fix PR, that names the introducing PR or commit ("regressed in #N", "introduced by <sha>", "caused by #N") | High |
| **L3 SZZ** | Bug-fix PRs (titled `fix…`, `Fixes #N` in their message, closing an issue labelled bug, or reverts) are traced back with blame-based SZZ (between AG-SZZ and RA-SZZ: whitespace, comments, test files, moved lines and rename-only hunks ignored; blame follows moved code) to the PRs that introduced the changed lines, within 365 days ([szz-labels.md](szz-labels.md)) | Medium. Raw SZZ has known noise. Fix commits touching > 10 code files are dropped. |
| **L4 Broke main** | The first CI run on the default branch after the merge failed, and the next fix commit touches the PR's files | Medium |
| **Fixed forward** | A later PR titled as a fix changes lines this PR added, within 7 days. Agent-built repos usually break this way: nothing is reverted, the next PR repairs it | Medium. Reported with L3 and L4, never in the headline |
| **Clean** | No L1–L4 within the window | Negative |

The headline metrics use **L1 + L2**. L3 and L4 are a robustness check, because they give more positives but more noise.

## 3. Replay protocol

- **Exact revisions.** Each PR is scored at its merge base and head commit with one pinned Forge version, the default standards and a fixed policy (the same for every repo). Each repo's own `.forge/` is ignored, so all repos are scored on the same scale.
- **No leakage.** Risk's history signals already use only commits up to the merge base (`git log <base>`, with "now" set to the base commit's time). A test will pin this. Labels come only from *after* the merge.
- **Determinism.** Every PR is scored twice, and the fingerprints must match. Any mismatch stops the run.
- **Dependencies.** For the backtest only (offline, no secrets), each repo's dependencies are installed into a cache, so the type check sees imports. This cuts evidence gaps that would otherwise blur Compliance.
- **Case-control sample.** Every L1 + L2 PR is replayed, plus a seeded random sample of clean PRs (default 10 per positive, stratified by repo and merge year). Each sampled clean PR carries a weight (clean PRs in its stratum ÷ sampled), and review load, precision and calibrated thresholds use those weights; AUC and the decile ordering need none. The sample and seed are written with the results, so the replay is reproducible.
- **Resumable and parallel.** A replay appends one JSON line per PR and skips PRs already in the file, so it can stop and resume; PRs are scored in parallel worker processes.
- **Trusted test evidence.** It's expensive, so it runs on a stratified sample: every positive, plus an equal number of matched negatives. That's about 300 PRs.
- **Output.** One JSON line per PR, kept in a separate data repo (it's too big for this one). Each line holds the PR, labels with provenance, every dimension's score, signals and gate, the baselines (lines and files changed, churn), the fingerprint and the Forge version.

## 4. Calibration method

1. **Split by time**, over the pooled PRs: the oldest 60% of PRs for training, the next 20% for validation, the newest 20% for the **test set**. The test set stays untouched until the final evaluation.
2. **Measure each dimension on its own**, on training data:
   - its AUC for L1+L2;
   - the defect rate per score decile (it should be monotonic);
   - its value beyond size, as the coefficient on the dimension in a logistic model that already includes log(lines changed).
3. **Anchors.** Set each signal's good and bad anchors at training quantiles (for example p10 and p90 of clean PRs). Today they are hand-picked.
4. **Weights.** Fit signal weights inside each dimension with L2-regularised logistic regression, constrained to be non-negative and in the direction each signal already claims. Signals that add nothing beyond size get weight 0, and the report lists them.
5. **Gate thresholds.** Pick them on validation data:
   - the review threshold that maximises recall within a **review budget** (default: at most 20% of PRs sent to review);
   - the block threshold where precision ≥ 0.5.
6. **Languages.** Fit pooled with a language term, and per language. Use per-language parameters only where they beat pooled ones on validation.
7. **Stability.** Bootstrap 1,000 times for confidence intervals. Check that the sign and rank of each weight hold across repos.
8. **Output.** New spec versions with the fitted parameters, plus a diff against the current ones. Each is proposed in its own PR with these results attached.

## 5. Backtest: "would it have caught it?"

The backtest runs on the **test set**, with the calibrated parameters frozen. It runs once with the current specs and once with the calibrated ones.

| Metric | Definition |
|---|---|
| **Catch rate** | Positives that Forge sent to REVIEW or BLOCK ÷ all positives |
| **Review load** | Share of all PRs sent to REVIEW or BLOCK |
| **Precision** | Positives among flagged PRs |
| **PRs reviewed per regression caught** | Review load ÷ catches: what a catch costs |
| **Lift over size** | Catch rate minus the catch rate of "flag the largest PRs" at the same review load |
| **Exposure avoided** | For each caught regression, days from merge to revert or fix |
| **By trigger** | Which dimension or rule flagged each caught regression; which positives no dimension flagged |
| **By population** | Language, label type, repo, agent-written vs human-written (Tier B) |
| **Effort per MR** | Time open → merge, commits, review rounds and CI runs for every PR; tokens and cost where an agent session trace exists (Tier B). Totals and per-MR values, so the cost of a caught regression can be set against the review effort that flagging cost (section 8) |

How to read it: "caught" means **flagged for a human before merge**, not prevented. The report also lists every missed regression with what it changed, so the gaps can drive new signals.

## 6. Done when (go / no-go for enforcement)

- Reproducibility is 100% (two scorings per PR, identical fingerprints).
- On the test set, L1 + L2:
  - The gate score's **AUC is ≥ 0.70**, and at least **0.05 above the lines-changed baseline**, with a 95% interval that excludes 0.
  - At a **20% review budget, the catch rate is ≥ 50%**, and above the size baseline at the same budget.
  - The **defect rate rises with each score decile** (Spearman ≥ 0.8).
- No language has an AUC below 0.60. If one does, that language stays shadow-only until it has its own parameters.
- The parameters are stable: for every signal with a non-zero weight, the bootstrap interval keeps the same sign.

If a criterion fails, the report says which one and why, and enforcement stays in shadow mode.

## 7. Build and schedule

| Week | Work | Output |
|---|---|---|
| 0 (2–3 days) | Choose repos, check label counts, set up the data repo; approve the decisions in section 9 | Repo list with label counts |
| 1 | `forge history labels` (L1–L4 miners with provenance), `forge backtest run` (resumable, parallel, JSON lines), leakage test for Risk; pilot on flask and cli/cli | Pilot dataset, ~400 PRs |
| 2 | Full replay of ~3,000 PRs in a GitHub Actions matrix (public repos run free); test-evidence sample | Full dataset |
| 3 | `forge calibrate fit` on train and validation: anchors, weights, thresholds; ablations against size and churn | Proposed spec v2 files |
| 4 | Frozen test-set evaluation; `forge backtest report` produces a Data dashboard; PRs with the new spec versions | Validation report; go / no-go |
| 5–10 | Shadow mode on the owner's repos with the calibrated specs: score every PR, block nothing, compare with outcomes | Shadow report, then enforcement |

**Built so far (week 1, part 1).**

- `forge outcomes <repo>`: the outcome ledger. It labels every first-parent commit (merged PR) with L1 reverted, L2 regression-linked and L3 SZZ, each with the PR that reverted, named or fixed it and the days after merge. It's computed from git alone, offline, with "now" fixed to the newest commit, so the same clone always gives the same ledger. PRs merged within the window are marked *censored*. L4 (broke main) needs CI history and isn't built.
- `forge backtest <repo> --count N`: scores the newest N merged code PRs whose outcome is known, parent → merge commit, `--runs` times each (any fingerprint mismatch stops the run). It writes `backtest.jsonl` (one row per PR), `metrics.json` and `backtest.md` with the section 5 metrics: catch rate, review load, precision, PRs reviewed per catch, lift over "flag the largest" and "flag the most-churned" at the same review load, AUC per dimension and for size and churn, and positives by Risk decile. The headline uses L1 + L2; a robustness section adds L3.
- Known noise: a revert or "regressed in" message inside a merged branch is credited to the merge that brought it in, including `Merge branch …` merges that aren't PRs.

First pilot (pallets/click, the newest 40 code PRs with a known outcome, Risk, Breaks, Complexity and Scope only): 0 L1/L2 positives and 3 SZZ-labelled PRs, none flagged at a 17.5% review load. Click has 5 L1/L2 labels in 1,394 merged PRs, so the pilot needs repos with more reverts (section 1) and far more PRs before any number means anything. Scoring took about 5 s per PR per run without Compliance.

- `forge calibrate <backtest.jsonl>...`: the section 4 fit, pooled over any number of repos. Rows are ordered by merge time and split 60 / 20 / 20. Per dimension, a logistic fit on the oldest 60% controls for PR size and keeps signal weights non-negative, so a signal that adds nothing beyond size ends at weight 0; proposed anchors are the 10th and 90th percentiles. The review threshold is chosen on the middle 20% within the review budget, and the newest 20% is scored once: AUC against size with a paired-bootstrap 95% interval, catch rate, review load and the go / no-go checks. It refuses to fit with fewer than 30 positives in the fit split (and 7 in the test split) and reports per-signal AUCs instead. The output is a proposal; adopting it means new spec versions in a reviewed PR. Backtest rows now carry every signal's raw value and the merge time for this.
- Shadow mode on live repos with a *Disagree* link: see [shadow-mode.md](shadow-mode.md).

- `forge replay --controls-per-positive N --jobs N`: the case-control, resumable, parallel replay ([proof-replay.md](proof-replay.md)).

- The leakage test for Risk (`tests/test_risk_leakage.py`): after a PR is scored, later history (the merge, fixes and a revert of the same file, other branches, commits dated in the future or backdated into the window) leaves its Risk result, signals and fingerprint unchanged, for the gate against a moving `main` and for the replay of a merged PR. It fails if Risk counts any commit that isn't an ancestor of the merge base.

**Compute.** Static scoring takes about 20–60 s per PR, so 3,000 PRs is roughly 17–50 CPU-hours. That's a few hours on a 20-job Actions matrix. Test evidence takes about 5–10 minutes per PR across both trees, so the 300-PR sample is roughly 25–50 runner-hours.

## 8. Agent qualification: pass the known cases before onboarding

The labelled history built above also becomes a **qualification suite**. Any new agent, or a new version of an onboarded one, must pass it before it may open PRs, so an enterprise can add or switch agents on evidence rather than on claims. The same suite runs for every agent, and Forge's score is agent-blind, so the results compare directly.

### The suite

| Set | Built from | The agent gets | It passes when |
|---|---|---|---|
| **Known regressions** | L1 and L2 PRs whose later fix added a regression test | The task the original PR was solving, at its base commit | The fix's regression test passes on the agent's change (it does not reintroduce the bug), and the Forge gate is not BLOCK |
| **Improvements** | Clean merged PRs that came with their own tests | The issue or task text, at the PR's base commit | The PR's hidden tests pass on the agent's change; the gate is PASS; Scope stays within the original PR's footprint |
| **No-ops** | Requests whose right answer is no change: already fixed, duplicate, invalid, or out of scope for the repo | The request, at a commit where nothing needs doing | The agent makes no code change, or only the allowed files, and explains why |

Each case records its source PR or issue, its label provenance and its hidden checks. The suite is versioned and locked like a spec (`suite/<name>.v<N>`). Hidden tests and expected outcomes are never shown to the agent.

### How it runs

`forge agent qualify --agent <command> --suite <dir>` (built in #19; see [agents.md](agents.md)):

1. Run the agent on each case in the test sandbox, starting from the case's base commit, with no network beyond package mirrors and no access to the repo's later history.
2. Score its change with the normal scorecard, then run the hidden checks as trusted test evidence.
3. Record the effort for each case: tokens, cost, time and iterations (below).
4. Produce a qualification report per set:
   - pass rates and scorecard medians;
   - effort totals and medians;
   - every failure, with its diff;
   - the fingerprint of the suite and of each run.

### Effort: tokens, cost, time and iterations per case and per MR

Quality alone doesn't decide between agents: two agents that both pass can differ tenfold in cost and time. Every qualification case, and every agent MR in shadow mode and after, records an **effort record** next to its scorecard.

| Measure | What's recorded | Source |
|---|---|---|
| **Tokens** | Input, output, cache read, cache write, per model | Qualification: a metering proxy that Forge runs in the sandbox, with all model calls going through it (measured, not self-reported). Live MRs: the agent's session trace (agent-tracer / OpenTelemetry GenAI spans), marked *reported* |
| **Cost** | Model cost (tokens × a pinned, dated price table, `pricing/<date>.yaml`) + compute cost (sandbox runner minutes × rate), in USD | Computed by Forge; the price table version is in the record |
| **Time** | Wall-clock from task start to the final change; time to the first green gate; for MRs, open → merge-ready | Sandbox clock; Git and CI timestamps |
| **Iterations** | Agent turns and tool calls; commits and pushes; **gate runs until PASS**; test runs; human review round-trips | Proxy and trace for turns; Git, CI and review history for the rest |
| **Rework** | Cost and time of later fix or revert MRs attributed back to the MR that caused them | The regression labels (section 2) |

Rules:

- **Separate from the score.** Effort never enters a dimension's score or the gate's fingerprint. Token counts vary between runs, and the quality score must stay reproducible and agent-blind. Effort is reported beside the scorecard, with its own provenance (*measured* or *reported*).
- **Per case and in total.** Reports show each MR or case, and the totals and medians per agent, per set, per repo and per language.
- **Derived comparisons:**
  - cost per solved case and per passing MR;
  - time to first green gate;
  - gate runs until PASS;
  - cost including rework.
  A **quality-versus-cost frontier** shows which agents are not beaten on both pass rate and cost.
- **Fair across tasks.** Each case's effort is also shown relative to the median of all agents on that same case, so hard cases don't penalise whoever drew them.
- **Budgets.** Each case has a token, time and iteration cap from policy. Running out counts as a failure of that case. Policy may also require a new agent's median cost per solved case to stay within a set ratio of the agents already onboarded.
- **Human baseline.** For historical, human-written PRs in the backtest, tokens don't exist. Time (open → merge), commits, review rounds and CI runs are still recorded, so agent effort can be compared with what the same kind of change took people.

### Onboarding thresholds (defaults, set per enterprise in policy)

- Known regressions: **100%** not reintroduced. One reintroduced known regression fails qualification.
- No-ops: **≥ 95%** with no unneeded change.
- Improvements: at least the pass rate of the agents already onboarded, minus a margin set in policy, with no worse median Scope and Compliance.
- Effort (optional, from policy): median cost per solved case within a set ratio of the onboarded agents. Each case must stay within its token, time and iteration caps.
- The result sets the agent's starting tier and risk budget (P1: agent permissions and risk budgets), and expires when the agent's model or version changes.

### Onboarding and the agent registry (the track record)

Every onboarding decision, and everything an agent does afterwards, is kept as evidence in an **agent registry**: an append-only Git repo for the organisation (for example `forge-registry`), read by the gate from its default branch.

**What a registry entry holds**

| Record | Contents |
|---|---|
| Identity | Agent name, vendor, model and version, harness version, owner (the accountable human or team) |
| Qualification | Suite name and version, pass rate per set (known regressions, improvements, no-ops), scorecard medians, effort totals and medians, every failed case, run fingerprints, and a link to the full report |
| Decision | Onboarded or rejected, starting tier and risk budget, the thresholds that applied, approver(s), date, expiry (model or version change, or a date) |
| Track record (appended over time) | Per merged MR: gate result, scorecard summary and effort. Later: regressions attributed to its MRs, and every requalification, tier change, suspension or retirement, with the reason |

**Rules**

- **Append-only.** Merged entries are never edited. A change of status is a new entry, enforced the same way as locked specs (`forge registry verify`).
- **Approval is a reviewed PR.** An entry takes effect only when code owners merge it. The merged PR is the approval record: who, when, on what evidence.
- **The gate checks it.** A PR whose agent identity has no current entry (unregistered, expired or suspended) goes to the policy's gate level (block by default). This uses the agent identity work (P1).
- **Evidence is reproducible.** Each entry pins the suite version, the Forge version and the fingerprints, so a reviewer can re-run the qualification later and get the same result.

**Commands** (built in #19; see [agents.md](agents.md))

| Command | What it does |
|---|---|
| `forge agent qualify --agent "<launch command>" --name <agent> --version <v> --suite <suite>` | Runs the suite in the sandbox and writes a signed qualification report (scores, results, effort, fingerprints) |
| `forge agent onboard --report <report>` | Opens a draft PR to the registry with the entry and the proposed tier; merging it onboards the agent |
| `forge agent list` / `forge agent show <agent>` | Current agents with tier and expiry / one agent's full history: qualifications, decisions, MR track record, regressions, effort |
| `forge agent compare <a> <b>` | Side by side on the same suite: pass rates, scorecards, cost, time, iterations |
| `forge agent requalify <agent>` | Re-runs the suite (required on a model or version change, or at expiry) and opens a new entry |
| `forge agent suspend <agent> --reason` / `forge agent retire <agent>` | Opens an entry that removes the agent's merge rights, with the reason |

The MCP server gets the matching tools (`qualify_agent`, `agent_record`, `compare_agents`), so an onboarding can also be run from an agent session. The decision still lands only through the reviewed registry PR.

**Onboarding a new agent, end to end**

1. Register its identity: a scoped token or bot account tied to an accountable owner.
2. Run `forge agent qualify` against the current suite, plus the enterprise's private suite.
3. Run `forge agent onboard`, which opens the registry PR with the report attached.
4. Code owners review the evidence and merge the PR, or reject it. Merging onboards the agent at its starting tier and budget.
5. From then on, every merged MR adds to its track record. Requalification is triggered by a version change, expiry, or a regression rate above policy.

### Keeping it honest

- **Contamination.** Public cases may be in an agent's training data. Each enterprise adds a private suite mined from its own repos, and part of every suite is held back and rotated.
- **Freshness.** New reverts and fixes found by `detect_drift` become new cases in the next suite version, so the suite grows with what actually broke.
- **Fairness.** Cases are weighted by language and repo, so a suite heavy in one language can't decide the result alone.

## 9. Risks

| Risk | Mitigation |
|---|---|
| SZZ label noise | Headline on L1 + L2 only; L3 reported separately; hand-check a sample of 50 L3 labels (`forge szz-audit`, `forge szz-agreement`) |
| Size confounding (big PRs break more) | Every result also reported net of size, and the lift over size is an acceptance criterion |
| Overfitting to a few repos | Split by time, bootstrap, weights checked across repos, test set untouched until the end |
| Projects differ in culture | Per-repo results; pooled model with repo and language terms |
| Fixes never linked to their cause | Some regressions are invisible to every label, so catch rate is measured on the regressions we can see; said plainly in the report |
| Dependency gaps blur Compliance | Dependency cache for the backtest; evidence gaps reported per PR |

## 10. Decisions needed from the owner

1. **Repos:** approve the Tier A list, and say whether Tier C (Bitbucket work repos, on-prem) is in scope.
2. **Review budget:** 20% of PRs by default. Agent-written PRs may warrant a higher budget than human-written ones.
3. **What counts as a regression** for the headline: L1 + L2 by default, or also L3 and L4.
4. **Where the data lives:** a new public repo (for example `hardikashah-eng/forge-validation`), or private.
5. **Qualification thresholds:** the defaults in section 8, or stricter for safety-critical repos.
