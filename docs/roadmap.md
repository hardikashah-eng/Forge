# 90-day roadmap

| Days | Priority | Deliverable | Done when |
|---|---|---|---|
| 1–15 | P0 | **Harden the compliance engine, enforcement and reproducibility.** Fail-closed gates, trusted policy revision, tool isolation, `pull_request_target` gate, tiers and caps, test integrity (Python), `forge baseline`. Next: tests run in a token-free sandbox job, with results passed to the trusted gate as verified CI evidence. | Branch protection on; identical fingerprints across N runs on every baseline PR |
| 16–30 | P0 | **Repository risk profiling and criticality-aware scoring.** `scan_repo` and `propose_profile` (history, churn, bug-fix commits, fan-in, coverage), reviewed `risk-profile.yaml`, Risk dimension weighted by criticality. Adopt each repo's existing linter config when proposing standards. | Profile proposed and reviewed for 3 repos; Risk score posted on PRs |
| 31–45 | P0 | **Test integrity, syntax-tree scope analysis and anti-gaming.** Mutation testing on changed lines, fluff ratio, dead additions, clone detection, Breaks dimension (removed APIs with callers). | Each shortcut in the anti-gaming table has a test that proves it's caught |
| 46–60 | P1 | **Provenance and C++.** Agent Trace / git-ai line attribution, agent-tracer session evidence, C++ runner (clang-tidy, compiler flags, `banned_includes`, MISRA pack). | C++ PRs scored; scorecards show which agent wrote what |
| 61–75 | P1 | **Validate against history.** Replay at least 1,000 PRs; label reverts and follow-up fixes (SZZ); compare with PR-size and churn baselines; fit and freeze weights. | Forge beats size and churn on AUC; defect rate rises with each score decile |
| 76–90 | P1 | **Cross-repo risk and a governance dashboard.** Change-set aggregation, org profile registry, per-agent comparison, dashboard. | Linked PRs merge together or not at all; agent leaderboard |

## Validation testbed

- The user's own GitHub repos (agent-written PRs with known outcomes).
- Public projects with long PR and defect history. The first baseline uses pallets/flask, pallets/click, psf/requests, encode/httpx and Textualize/rich ([baseline/](baseline/)).

## Initial success criteria

- 100% reproducibility for identical, fully pinned inputs.
- At least 1,000 historical PRs evaluated.
- Risk prediction better than simple baselines (PR size, file churn).
- Policy violations and test tampering detected consistently.
- Less unnecessary human review with no increase in missed defects.
