# Roadmap

The status of each step is kept in the README ([By roadmap step](../README.md#by-roadmap-step)), so feature PRs never edit this table.

The order changed on December 18 after a review of comparable tools (see [Positioning](#positioning)): proof comes first, Forge also learns to *approve* low-risk work instead of only blocking, it reads evidence other tools already produce, and it reaches Bitbucket and GitLab. Rows are in build order; the nightly build takes the first unfinished slice.

| Order | Priority | Deliverable | Done when |
|---|---|---|---|
| 1 | P0 | **Harden the compliance engine, enforcement and reproducibility.** Fail-closed gates, trusted policy revision, tool isolation, trusted gate on `workflow_run`, tiers and caps, test integrity, `forge baseline`, sandboxed test evidence, REVIEW bound to a human approval, fail-closed registry, agent risk budgets. Remaining: a hardened sandbox (no network during tests, evidence cross-checked independently: exit status vs report, report hash, expected test set; then containers or microVMs). | Branch protection on; identical fingerprints across N runs on every baseline PR; sandbox evidence can't be forged by the code under test |
| 2 | P0 | **Prove it: outcomes, backtest and shadow mode** *(moved up from days 61–75)*. An outcome ledger that labels merged PRs as reverted (L1), regression-linked (L2), SZZ-traced (L3), broke main (L4) or fixed forward (a fix PR changes lines another PR added days before; how agent-built repos break); a backtest that replays history and reports catch rate, review load, precision and lift over "flag the largest PRs" and churn; shadow mode on live repos that records Forge's verdict next to the eventual outcome; an "Incorrect?" link on every scorecard that records a person's disagreement. Then calibrate and freeze weights ([validation-plan.md](validation-plan.md)). Since the December 19 pilot: calibration is **pooled across repos**, never per repo; the replay is **case-control** (every labelled PR plus a seeded sample of clean ones, metrics weighted back) and **resumable and parallel**. | ≥ 1,000 historical PRs replayed across the pooled repos, including every L1/L2 PR; Forge beats size and churn on AUC; defect rate rises with each score decile; shadow mode running on 3 repos |
| 2a | P0 | **JavaScript** *(new, December 19)*. Score `.js`, `.mjs`, `.cjs` and `.jsx` like TypeScript in every dimension and in Compliance (pinned ESLint, Prettier and `tsc --checkJs`), and include them in outcome labels. Several target repos (AIInfraTools) are mostly JavaScript and are scored as nothing today. | A JavaScript PR gets a full scorecard; AIInfraTools in the backtest and in shadow mode |
| 2b | P0 | **Repo benchmarks: one command qualifies and compares agents on your own repository** *(new, December 24)*. Forge runs the whole qualification workflow: it finds or mines tasks (Forge suites, Repo2Bench, custom cases), runs each agent through a replaceable execution backend (the native sandbox, or Harbor with local Docker), captures every patch, re-judges it with the gate's scorecard and policy, and reports **Mergeable@1** (first attempts that pass the task *and* get a Forge PASS) and **cost per approved solution**, with paired 95% intervals, the benchmark's blind spots and requalification on any configuration change. A benchmark never approves an agent: the registry PR does. Eleven one-day slices, import before execute ([design/2026-12-24-repo-benchmarks.md](design/2026-12-24-repo-benchmarks.md)). | Three agents compared on identical tasks from one repo with no manual Harbor or Repo2Bench command; every qualification decision carries its full evidence (task, configuration, patch, tests, cost, isolation); a deliberately uncovered work category can't get an approval recommendation |
| 3 | P0 | **Repository risk profiling.** `scan_repo` and `propose_profile` (history, churn, bug-fix commits, fan-in, coverage) draft `.forge/risk-profile.yaml` for review; adopt each repo's existing linter and type-check config when proposing standards. | Profile proposed and reviewed for 3 repos |
| 4 | P0 | **Risk-based auto-approval** *(new)*. Four modes per repo: off, dry run (comment only), auto-approve (a person merges), auto-merge. A PR qualifies only if every gate passes, its author is a person or an onboarded agent within its risk budget, every changed path is below a criticality threshold, and no protected path (CODEOWNERS, workflows, auth, release) is touched. Track agreement with human reviewers (correct approval, wrong approval, correct hold, unnecessary hold) and stop automatically when the revert or rollback rate of auto-approved PRs passes a limit. | Dry run agrees with reviewers on 3 repos for 4 weeks; no auto-approved PR reverted in the pilot |
| 5 | P1 | **Evidence adapters** *(new)*. Read results other tools already produce, from trusted CI artifacts: SARIF (Semgrep, CodeQL and other scanners), dependency advisories (OSV) and coverage (Cobertura, LCOV). Optionally read LLM reviewer findings (CodeRabbit, Greptile, Claude and others) as **advisory** evidence that is shown on the scorecard but never changes the score or fingerprint. | New high-severity findings and lost coverage on changed lines reach the gate; LLM findings shown but excluded from the fingerprint |
| 6 | P1 | **Provenance.** Read [Agent Trace](https://agent-trace.dev/) records (the open attribution spec; Git AI implements it) for line-level human / AI / mixed attribution; agent-tracer session evidence; then signed agent execution provenance in place of bot accounts and `Forge-Agent:` trailers. | Scorecards show which agent wrote which lines; an unsigned agent claim can't satisfy the registry |
| 7 | P1 | **Bitbucket and GitLab** *(new)*. Post the scorecard and set the build status / commit status on Bitbucket Cloud and GitLab, with a trusted pipeline for each; Bitbucket first. | The same PR scores identically on GitHub, Bitbucket and GitLab |
| 8 | P1 | **Anti-gaming depth.** Mutation testing on changed lines, fluff ratio, a tested loader for YAML-defined custom dimensions. | Each shortcut in the anti-gaming table has a test that proves it's caught |
| 9 | P2 | **Cross-repo enforcement and a governance dashboard.** Linked PRs merge together or not at all; org profile registry; per-agent comparison; dashboard. | Linked PRs merge together or not at all; agent leaderboard |

**December 19 pilot.** Outcomes on 11 Tier A repos (39,282 merged PRs) found 128 reverted or regression-linked PRs: 0.33%, and no repo with the 30 the plan required. The owner's repos are weeks old, fix forward instead of reverting, and one is mostly JavaScript. Hence the step 2 changes and step 2a; steps 4 to 9 don't depend on outcome rates and keep their order ([validation-plan.md §1](validation-plan.md#1-data)).

**December 24.** Two engineering proposals (a Forge / Harbor integration and a Forge / Repo2Bench guide) moved agent qualification on a team's own repository up to step 2b: Forge already had the sandbox, metering, hidden checks, mined suites and registry, and lacked the workflow around them. Step 2b doesn't depend on outcome rates, and its claims stay "accepted by Forge's policy" until step 2 proves what a PASS predicts.

Agent qualification before onboarding (known regressions, improvements and no-ops) shipped in #19; its suites will be mined from the outcome ledger in step 2 ([validation-plan.md §8](validation-plan.md#8-agent-qualification-pass-the-known-cases-before-onboarding)).

## Positioning

Reviewed December 18, 2026. What Forge is for, next to the tools a team may already run:

| Kind of tool | Examples | How they decide | Where Forge differs |
|---|---|---|---|
| AI review bots | CodeRabbit, Greptile, Cursor Bugbot, Copilot code review, Graphite | An LLM reads the diff (some index the whole codebase) and comments | Forge's verdict is deterministic, explained by a locked formula and reproducible by fingerprint. The bots catch logic bugs Forge can't; step 5 reads their findings as advisory evidence rather than competing with them. |
| Static quality gates | SonarQube (incl. its gate for agentic AI), CodeScene | Rules and thresholds on new code | Forge adds reviewed criticality, test-integrity and gate-tampering checks, and per-agent qualification. |
| Risk-based auto-merge | MergeShield, Dash0 AutoMerge, Vercel (internal), GitLab MR risk assessment (in development) | Mostly an LLM or per-criterion AI evaluator scores risk; low risk merges without a person | Forge's score can't be argued with by the PR it scores (no prompt to inject), agents qualify *before* they are trusted, and the gate defends itself. Step 4 adds the approval side; step 2 supplies the evidence those products publish. |
| Agent evaluation on your own repo | codeprobe, Repo2Bench with Harbor, in-house benchmarks | Tasks mined from history, agents run in sandboxes and ranked by tests passed (Pass@1) and cost | Forge counts only changes its policy would accept (Mergeable@1), checks test integrity and blind spots, and ties qualification to an append-only registry, a track record and the merge gate. Step 2b uses Harbor and Repo2Bench as a backend and a task source instead of competing with them. |

What Forge must still prove: outcome evidence (step 2), and that it lowers review load, not just adds a gate (step 4).

## Validation testbed

- The user's own GitHub repos (agent-written PRs with known outcomes).
- Public projects with long PR and defect history. The first baseline uses pallets/flask, pallets/click, psf/requests, encode/httpx and Textualize/rich ([baseline/](baseline/)).

## Initial success criteria

- 100% reproducibility for identical, fully pinned inputs.
- At least 1,000 historical PRs evaluated, and shadow mode running on live repos.
- Risk prediction better than simple baselines (PR size, file churn).
- Policy violations and test tampering detected consistently.
- Less unnecessary human review with no increase in missed defects, measured as auto-approval agreement with reviewers and the revert rate of auto-approved PRs.
