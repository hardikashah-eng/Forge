# Fluff: added code the change doesn't need

Status: **design, not built** (backlog FRG-06, roadmap days 31–45). December 19, 2026.

Nothing here changes a locked spec. The proposed home for the formula is a new locked spec, `spec/scoring/scope.v3.md`, adopted in its own reviewed PR (see [Where the formula lives](#where-the-formula-lives)).

## The short version

Forge can't know the minimum code a feature needs: that's not computable in general. What it can measure, with no LLM tokens, is **how much of the added code the repo's own checks actually need**. Added code is fluff when nothing requires it:

1. **Removal test.** Take each group of added code out, rebuild, type check and rerun the tests that execute it. If everything still passes, the group isn't needed by any check.
2. **Reach.** Added code that no test executes *and* no entry point can reach is dead on arrival.
3. **Duplication.** Added code that copies code the repo already has (already measured by Reusability `clones` and `reimplemented`).

The removal test is only as strong as the tests. So every fluff number is reported with a **confidence** taken from the mutation score on the changed lines (FRG-05). When the tests are weak, the removal-test part is shown but not scored.

The result is a **lower bound**: Forge never claims code is fluff unless a check proved it unneeded or a static tool proved it unreachable. That is the right direction for a gate, because a false "fluff" accusation costs more trust than a missed one.

## Why this matters for agent PRs

- Agent code is measurably more padded. SlopCodeBench (Orlanski et al., Mar 2026) found agent code **2.2× more verbose** than 48 maintained Python repos (mean verbosity 0.32 vs 0.11), and verbosity rose in **89.8%** of agent trajectories as agents extended their own code.
- A large study of real repositories (Mao et al., 2026: 19,816 AI-involved files vs 36,467 matched human files) found AI files longer (171 vs 132 source lines per file) but with *less* duplication (18.7% vs 25.9% duplicated lines). So line count and clone rate alone don't capture agent fluff; necessity does.
- TRIM (Mathai et al., Columbia and Google, 2026) removed **18–33%** of the edited lines from agent bug-fix patches with tests still passing, and preserved correctness on **327 of 330** SWE-bench Verified repairs. That is direct evidence that a test-driven removal check finds real fluff in agent patches.

## Definitions

- **Added code lines (`A`)**: added lines in code files of the canonical diff, minus exempt lines (below).
- **Group**: the unit the removal test takes out. Built from the syntax tree, never from raw hunks, so a removal never leaves code that can't build:
  - a new function, method or class *together with* every hunk that calls or imports it;
  - otherwise, all added hunks inside one existing function (or one file, outside functions).
  Groups are ordered by path, then first line. The order is part of the spec, so results are reproducible.
  Built by `forge fluff-groups` (FRG-06b): see [fluff-groups.md](../fluff-groups.md) and its [design record](2026-12-21-fluff-groups.md).
- **Oracle**: what must still pass with a group removed:
  - the build and type check of the affected packages, with the pinned toolchain;
  - the **stable selected tests**: tests whose per-test coverage touches the group, that passed at the head in both the gate's normal test run and one confirmation run. A test that flips between the two runs is dropped from the oracle and listed as flaky.
  Tests come from `forge tests run`, so test files and runner config are the target branch's (see [trust-model.md](../trust-model.md#trusted-test-evidence)). Tests the PR adds run too.
- **Executed**: a line that at least one test executes, from per-test coverage collected in the head test run.

## The three measures

### 1. Removal test (`U_removal`)

Only **executed, non-exempt** groups are candidates. Taking out code no test runs always passes, which proves nothing; those groups go to the reach check instead.

Deterministic, coarse-to-fine, at most `2n + 2` check runs for `n` candidate groups:

1. **Confirm the oracle:** rerun the selected tests once at the head (1 run).
2. **Single removals:** for each candidate group in order, build the head without it and run its selected tests. Removable if the whole oracle passes (n runs).
3. **Joint check:** remove every individually removable group at once (1 run). If it passes, done.
4. **Greedy fallback** (only when the joint check fails, because two groups were each optional but not both): walk the removable groups in order and keep each removal only if the set removed so far still passes (at most n runs).

`U_removal` is the lines in the final removed set. This is not 1-minimal, and doesn't try to be: classic ddmin needs O(n²) runs in the worst case, while ProbDD and Perses show that syntax-aware, coarse-to-fine reduction gets most of the reduction with far fewer runs (Perses used **10%** of C-Reduce's test runs; TRIM matched hunk-level delta debugging, 32.9% vs 31.5% removed, with about **half** the validations). Forge needs a reproducible lower bound, not the smallest program.

Two buckets are reported but **not** counted as fluff:

- **Needed only by its own new tests:** groups whose only failing oracle tests are tests the PR added. Listed so a reviewer can see code that justifies itself.
- **Flaky:** groups whose verdict depended on a test dropped from the oracle.

### 2. Reach (`U_reach`)

A non-exempt added line is unreached when **no test executes it and a pinned static tool reports it unreachable** from the program's entry points and tests. Both conditions are required, so a missing test alone never makes code fluff.

| Language | Static reachability (pinned) | Coverage |
|---|---|---|
| Python | Forge's own syntax-tree reference graph (as in Scope `dead`) plus unreachable statements after `return`/`raise`/`break`/`continue`, the rules vulture reports at 100% confidence | Forge's per-test coverage map (FRG-06a, [design](2026-12-21-per-test-coverage-map.md)) |
| Go | `deadcode -test` (Rapid Type Analysis from `main` and test mains; sound for reflection per the Go team) | `go test -coverprofile` per package |
| TypeScript | unused files and exports (knip-style module graph) | c8 / istanbul |
| Rust | rustc `dead_code` and `unreachable_code` lints | llvm-cov |
| C, C++ | clang `-Wunused-function`, `-Wunreachable-code` | llvm-cov / gcov |

Added lines that no test executes but are statically reachable are **unverified**, not fluff. They lower confidence (below).

### 3. Duplication (already measured)

Clones (50-token windows) and reimplemented functions are measured by [Reusability v2](../../spec/scoring/reusability.v2.md). Fluff reports their lines in the total for the reader, but doesn't score them a second time.

## Formula

```text
unneeded    = |U_removal ∪ U_reach| ÷ A                         (the new scored signal)
fluff_total = |incidental ∪ U_removal ∪ U_reach ∪ cloned| ÷ changed code lines   (reported, not scored)
```

`incidental` is Scope v2's existing set (formatting-only code and lines outside a declared scope). `unneeded` isn't measured when `A = 0`.

## Confidence

Confidence comes from two numbers on the PR's added, non-exempt lines:

- `m` = mutation score on executed added lines (killed ÷ (killed + survived)), from FRG-05;
- `e` = executed added lines ÷ `A`.

| Confidence | Rule | What counts toward `unneeded` |
|---|---|---|
| High | `m ≥ 0.80` and `e ≥ 0.60` | `U_removal ∪ U_reach` |
| Medium | `m ≥ 0.60` and `e ≥ 0.40` | `U_reach`; `U_removal` listed, not scored |
| Low | anything else, or `m` not measured | `U_reach`; `U_removal` listed, not scored; signal marked partial |

`U_reach` always counts, because it rests on static proof plus no execution, not on test strength. The thresholds are proposed starting values; the [validation plan](../validation-plan.md) calibrates them.

The removal test and mutation testing share one engine: deleting a group is a large statement-deletion mutant. Runs and caches are shared, so FRG-05 and FRG-06 don't pay twice.

## Exemptions

Never counted as fluff (listed as exempt in `forge explain`):

- tests, docs, comments and docstrings, type-only declarations and stubs;
- paths under `fluff.exclude` (generated, vendored, third-party);
- **defensive code**: logging, metrics and timing calls (the "arid" lines Google's mutation system suppresses), `raise`/`throw`, error returns (`if err != nil { return … }`), input-validation guards, and assertions. These are often removable because tests rarely exercise failure paths, so they're exempt from the removal test. They still count when statically unreachable. A reviewed risk profile can set `fluff.defensive: count` for non-critical paths only;
- new public API that the PR declares (exported symbols in a declared scope), for the reach check only, since callers may live outside the repo.

## Cost budget

**Default: zero LLM tokens.** Every step is a build, a type check, a test run or a static tool.

| Step | Extra cost | Bound |
|---|---|---|
| Incidental lines, clones, dead functions | none (already in the scorer) | — |
| Coverage | none in run count: per-test coverage is collected in the existing head test run; instrumentation overhead to be measured in FRG-06b | 1 instrumented run |
| Static reach | one pinned tool per language, no PR code runs | seconds to a minute |
| Removal test | `n + 2` runs typical, `2n + 2` worst case, each running only the **selected tests** for that group | `max_groups: 24`, `max_runs: 50` |
| Cache | results keyed by SHA-256 of (tree with the group removed, selected test ids, toolchain fingerprint); a new push re-runs only groups whose code or tests changed | — |

Ways the budget stays small:

- **Only executed, non-exempt groups** are candidates; unexecuted ones go to the free static check.
- **Test selection by coverage:** each run executes only tests that touch the group. Regression test selection of this kind cut end-to-end test time by **32% on average, 54% for long suites** (Ekstazi, 615 revisions of 32 Java projects).
- **Syntax-tree groups** keep runs from wasting time on removals that can't build.
- **Incremental reuse:** like Stryker's incremental mode, unchanged groups reuse earlier verdicts across pushes. Google's mutation system shows how far scoping pays: limiting to changed, covered lines with one mutant per line and arid-line suppression cut the median from **820 to 7** mutants per change.
- **Parallel runs:** each single-removal run is independent, so runs can be spread over workers without changing the result.

**Determinism under the budget.** Run limits count runs, not seconds, so a slow machine can't change the answer. If a PR needs more than `max_groups` or `max_runs`, or the wall-clock safety cap (15 minutes) trips, `U_removal` is `n/a` (not partial) and only `U_reach` is scored. The budget values are recorded in the scorecard fingerprint.

**No LLM step is proposed.** TRIM found that agents asked to minimize their own patches failed in 3.8% to 44.9% of cases (patch inflation, wrong files, reintroduced bugs), while the deterministic search was both smaller and checkable. An LLM could at most propose a smaller rewrite for the author after scoring; that would cost tokens without changing the score, so it's left out.

## Comparing agents (qualification and the public scorecard only)

When the same task has several passing solutions (agents in a qualification suite, or the merged human PR), Forge can also report

```text
excess = (A_agent − A_min) ÷ A_min
```

where `A_min` is the smallest `A` among solutions that pass the task's hidden tests. This is fair across agents, but it needs a shared task, so it's used for qualification and the agent scorecard, never for gating a single PR.

## Gaming and limits

- **Adding a test that only pokes the fluff** makes it "needed only by its own new tests": listed, and mutation testing (FRG-05) shows whether those tests check anything.
- **Harness-aware code** (code that behaves differently under test) can fool the removal test the same way it fools the tests; it stays a residual risk in [trust-model.md](../trust-model.md).
- **Weak tests** make real logic look removable; that's what the confidence rule is for.
- The removal test runs PR code, so it runs in the sandboxed test job, never in the scorer, and passes results to the gate as test evidence.

## Where the formula lives

Proposed: a new locked spec `spec/scoring/scope.v3.md` that keeps Scope v2's four signals and adds `unneeded` (good 0, bad 0.30), with the confidence rule and exemptions above. Starting weights, to be calibrated by the validation plan: fluff 0.25, spread 0.20, size 0.20, dead 0.10, unneeded 0.25. Scope v2 stays locked so earlier scores remain explainable.

## Verification and validation

- **Seeded fixtures:** for 30 merged PRs from the baseline repos, inject known fluff (unused helper, redundant guard that tests execute, duplicate wrapper, unreachable branch) and known needed code. Target: precision ≥ 0.90 on high-confidence verdicts; recall reported.
- **External check:** on SWE-bench Verified agent patches, compare `U_removal` with lines beyond the gold patch, and with TRIM's reported 20% reduction.
- **Determinism:** 5 runs per fixture PR give identical verdicts and fingerprints, including with workers in parallel.
- **Cost:** median and 95th-percentile run count and wall time per PR on the baseline set stay within the budget.

## Sources

- [Wang et al., Probabilistic Delta Debugging (FSE 2021)](https://xiongyingfei.github.io/papers/FSE21a.pdf): ddmin O(n²) worst case vs O(n); inside HDD it cut reduction time by 63% on 40 subjects.
- [Toward a Better Understanding of Probabilistic Delta Debugging (2024)](https://arxiv.org/html/2408.04735v4): counter-based CDD matches ProbDD on 76 benchmarks; randomness doesn't matter.
- [Sun et al., Perses: Syntax-Guided Program Reduction (ICSE 2018)](https://web.cs.ucdavis.edu/%7Esu/publications/perses.pdf): 10% of C-Reduce's test runs, 38% of its time.
- [Mathai et al., TRIM: Reducing AI-Generated CodeSlop via Agent Trajectory Minimization](https://arxiv.org/pdf/2607.18161)
- [Orlanski et al., SlopCodeBench (Mar 2026)](https://arxiv.org/html/2603.24755v1)
- [Mao et al., A Large-Scale Empirical Study of AI-Generated Code in Real-World Repositories](https://arxiv.org/html/2603.27130v2)
- [Petrović et al., Practical Mutation Testing at Scale (Google)](https://arxiv.org/pdf/2102.11378)
- [Stryker: incremental mode](https://stryker-mutator.io/blog/announcing-incremental-mode/)
- [Gligoric, Regression Test Selection (Ekstazi), PhD thesis](https://users.ece.utexas.edu/~gligoric/papers/Gligoric15PhD.pdf)
- [The Go Blog: Finding unreachable functions with deadcode](https://go.dev/blog/deadcode)
- [vulture](https://github.com/jendrikseipp/vulture)
