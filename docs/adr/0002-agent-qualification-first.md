# ADR 0002: Lead with agent qualification, keep PR risk scores as supporting information

- Status: **proposed** (owner decision, December 30, 2026)
- Date: 2026-12-30
- Backlog: FRG-39, FRG-50 to FRG-63; parked FRG-06c to 06j, FRG-12, FRG-14, FRG-21, FRG-22, FRG-26, FRG-30, FRG-31, FRG-32, FRG-36, FRG-38, FRG-47, FRG-48, FRG-49
- Evidence: [proof/2026-12-20.md](../proof/2026-12-20.md), [harbor-benchmarks.md](../harbor-benchmarks.md), [design/2026-12-24-repo-benchmarks.md](../design/2026-12-24-repo-benchmarks.md)

## Context

Forge was planned as a deterministic merge gate whose PR risk scores decide what needs review. The first proof report replayed 1,177 merged PRs from 11 repositories, weighted to stand for 23,400. No dimension beat flagging the largest PRs. Pooled, Forge's reviews caught 48.6% of reverted or regression-linked PRs while flagging 48.9% of all PRs; flagging the 625 largest PRs caught 66.4%. Meanwhile, `forge agent compare` (PRs #253, #255, #256) can already run agents through Harbor and re-judge each patch with the gate, though only the do-nothing and reference-patch controls have run.

The market for PR review and risk-based approval is crowded and moving fast (CodeRabbit, Qodo, Dash0, Cursor, Claude Approvals). Testing agents on a team's own merged PRs is crowded too (RepoBench, benchmyrepo, Fullbeam, Stet, Superconductor). The narrower space that the pages we read don't claim is a deterministic verdict under the team's own policy, run on the team's own machine, with evidence a safety assessor can read: the case ISO 26262 Part 8 clause 11 raises for AI tools whose model can change without notice.

## Decision

1. Forge leads with qualifying coding agents on a team's own repository before they are trusted, aimed first at safety-critical teams.
2. PR risk scores stay, as supporting information. Six dimensions become informational; the Breaks and Structure rules keep blocking (PR #262). No new scored dimension and no weight fitting until a later proof shows a score beating PR size.
3. Auto-approval (step 4) and the fluff ratio (step 8) are parked, not deleted.
4. January's public moment is one three-agent comparison (step 2c) in place of the January 18 shadow-mode launch, published only if the owner says so.
5. Stop rule: the comparison is shown to five safety-critical teams in February. If none asks for a trial by February 28, Forge is kept as it stands, as a portfolio piece, and step 2d is not built.

## Consequences

- The nightly build works on step 2 (only #262), 2b and 2c first; it never makes a paid agent call or publishes, because those are owner slices.
- Parked work keeps its code on `main`; nothing is removed. Auto-approval stays off by default as today.
- Repo benchmarks support Python with pytest only, so the comparison must use a Python repository; C and C++, which most automotive code is, waits for step 2d.
- The README's *By roadmap step* headings keep their numbers; only the build order changed.

## Trade-offs

- **Narrow first segment.** Safety-critical teams are few and slow to buy. In exchange, they are the teams for whom a deterministic, offline verdict and an evidence trail matter most, and where hosted rivals don't say they fit.
- **Statistics aren't a moat.** RepoBench has paired intervals too; Forge's case rests on the policy verdict, test-integrity checks and offline runs.
- **Momentum.** Parking auto-approval stops work that rivals are shipping; if the gate ever leads again, it restarts behind them.

## Assumptions

- A team's policy changes which agent looks best (to be shown in step 2c; if Mergeable@1 tracks Pass@1 closely, the pitch weakens).
- Safety-critical teams want offline runs and assessor-ready evidence, and would pay for them. Willingness to pay has no evidence yet.
- The owner's employer allows these conversations; to be checked before anyone is contacted.

## Caveats

- No paid agent has run through `forge agent compare`; the first real run may expose cost, flakiness or Harbor problems the controls didn't.
- The rival list comes from public pages read on December 30. What a page doesn't mention isn't proof the product lacks it.
- The ISO 26262 mapping (step 2c) is an engineering reading of the standard, not a tool qualification.

## Alternatives considered

- **Keep the merge-gate plan and launch January 18 in shadow mode.** Rejected: the proof shows the scores don't beat PR size, and the approval market is crowded.
- **Drop Forge now.** Rejected: the qualification code is built, and one comparison plus five conversations is a cheap test before deciding.
- **Compete as a general agent benchmark.** Rejected: several open-source and hosted tools already do it.
