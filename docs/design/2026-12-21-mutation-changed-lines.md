# Mutation testing on changed lines

Status: **built** (backlog FRG-05, P0, roadmap step 8 "Anti-gaming depth"; January slice "Risk profiles and anti-gaming"). December 21, 2026.

Nothing here changes a locked spec. The result is evidence shown on the scorecard, never scored, never gated and never in the scorecard's fingerprint. A spec is proposed only for later, if the proof ever shows the number earns a place in a score (see [Follow-ups](#follow-ups)).

User docs: [../mutation-testing.md](../mutation-testing.md).

## Problem

Forge's test-integrity checks catch tests that are deleted, skipped, weakened or that assert nothing at all. They can't catch a test that asserts *something* but not the thing that matters: `assert grade(95) == "A"` passes whether the boundary is `>= 90` or `> 90`. An agent can add tests like that to make a change look tested, and coverage won't notice either: the line is executed.

Mutation testing asks the direct question: if this changed line were wrong, would any test fail?

## The backlog item and the goal it serves

| | |
|---|---|
| Item | FRG-05 "Mutation testing on changed lines" (P0, ~3 days) |
| Verification | Seeded mutants are caught or reported |
| Validation | A test that asserts nothing is flagged on a real PR |
| Feeds | FRG-06f: confidence of the fluff measure from the changed-line mutation score ([fluff.md](fluff.md#confidence)) |
| Goal | The anti-gaming row "Adding meaningless tests" in [trust-model.md](../trust-model.md) |

The December 20 proof replay found that none of Forge's eight scores beat flagging the largest PRs, and the draft policy keeps only Compliance and Security gating ([demotion.md](../demotion.md)). So this feature improves **evidence** for people and for later calibration; it adds nothing that can block or approve a PR.

## Goals and non-goals

Goals:

- A changed-line mutation score per PR, deterministic for the same revisions, policy and Python version, readable by later work (`MutationEvidence.score`).
- Surviving mutants listed with file, line and the exact change, so a reviewer can add the missing test or recognise an equivalent mutant.
- New tests that catch no mutant flagged.
- Same trust model as `forge tests run`: target-branch tests and runner config, trusted commands, optional sandbox user.
- Bounded cost: a budget in mutants, `n/a` beyond it, no partial scores.
- No new dependencies: the standard `ast` module.

Non-goals:

- Gating, or changing any dimension's score or the scorecard's fingerprint.
- Languages other than Python (later, per language, as runners allow).
- Detecting equivalent mutants.
- Per-test test selection (needs FRG-06a's coverage map).
- Incremental reuse across pushes.

## Design

1. **Targets.** Changed files the Python standards cover, minus test paths, trusted test paths and runner config. Lines: added or modified lines from the canonical diff (`Context.line_changes`), the same as every dimension.
2. **Mutants.** The file is parsed with `ast`. A walk in source order skips arid code (logging and `print` calls, `assert`, `raise`), annotations, decorators, f-strings and `TYPE_CHECKING`/`__main__` guards. Each node offers mutations from eight operators (boundary, negate-compare, arithmetic, boolean, drop-not, negate-condition, return-none, constant). The replaced text is the node's exact source range (UTF-8 byte columns) and the replacement is `ast.unparse` of the mutated node in parentheses, so the rest of the file, comments included, is byte-identical. Per line, the first `per_line` mutants by fixed operator priority then column are kept; a mutant whose file doesn't compile is dropped. No randomness.
3. **Budget.** If more than `max_mutants` remain, the result is `n/a` before anything runs.
4. **Run.** The tree is prepared exactly as `forge tests run` prepares the head (`testrun.prepare`). Setup runs once; then the unmutated tests run once, and the tests that pass are the oracle. For each mutant: write the mutated file (taking it back from the sandbox user first), drop stale bytecode, run the tests with `PYTHONDONTWRITEBYTECODE=1`, restore the file, classify.
5. **Classify.** Killed if an oracle test fails or doesn't report; timeout if the run hit the per-mutant timeout (counted as caught); survived otherwise.
6. **Score.** `(killed + timeouts) / (killed + timeouts + survived)`, or `None` when not measured.
7. **Evidence.** A pydantic model sealed with a SHA-256 of its contents, timings and the machine-derived per-mutant timeout excluded. `forge score --mutation-evidence` verifies it and appends a section to the scorecard Markdown through the `score_extras` hook, after the score is computed.

### Architecture

```mermaid
flowchart LR
  subgraph sandbox job ["sandbox job (runs PR code)"]
    ctx[open_context: base, head, policy trees] --> tg[targets: changed Python source lines]
    tg --> plan[plan: ast mutants, per-line priority]
    plan -->|over max_mutants| na[n/a]
    plan --> prep[testrun.prepare: target-branch tests and config]
    prep --> setup[setup once] --> clean[unmutated run: oracle]
    clean --> loop{{each mutant: write, run tests, restore}}
    loop --> ev[(mutation.json, sealed)]
  end
  subgraph score job ["score job (never runs PR code)"]
    sc[forge score] --> card[scorecard: score, gate, fingerprint]
    ev --> extra[score_extras: Mutation section]
    card --> md[scorecard Markdown]
    extra --> md
  end
```

The score and fingerprint are computed before `score_extras` runs, so the mutation section can't reach them. `tests/test_mutation.py` asserts the JSON scorecard is identical with and without `--mutation-evidence`.

### Where the code lives

Following CONTRIBUTING.md, no shared file changes: `src/forge/mutation.py` (engine), `src/forge/commands/mutation.py` (`forge mutate`, `forge score --mutation-evidence`), `src/forge/mcp_tools/mutation.py` (`mutation_report`), `tests/test_mutation.py`, `docs/mutation-testing.md`.

## Alternatives considered

| Option | Pros | Cons | Why not now |
|---|---|---|---|
| **mutmut / cosmic-ray / mutatest** | Mature operator sets, caching | A new dependency in the trusted path; whole-project mutation by default; their own runners and result formats; versions would have to be pinned into the fingerprint | Changed-line scoping and Forge's trusted test preparation matter more than operator breadth; stdlib `ast` is enough for eight operators |
| **Mutating the AST and unparsing the whole file** | Simplest code | Drops comments and reformats every line; a test that reads source would fail for reasons unrelated to the mutant | Splicing the node's exact byte range keeps everything else identical |
| **Text/regex operators** | Language-neutral | Mutates strings and comments, misses precedence, produces many uncompilable mutants | `ast` is exact for Python; other languages get tree-sitter later |
| **Random sampling over budget** (Google picks one random mutant per line) | Always produces a number | Not reproducible without a seed tied to the revision; a sample changes the answer when the PR grows by one line | `n/a` beyond a mutant budget matches the fluff design's "n/a, not partial" rule |
| **Scoring it as a dimension now** | Visible in the gate | The proof replay hasn't shown any dimension beats PR size; a new scored signal would be one more unproven number, and equivalent mutants make it noisy | Evidence first; a spec only if the proof earns it |

## Testing

`tests/test_mutation.py` (real git repos, real pytest runs):

| Behaviour | Test |
|---|---|
| Only changed lines, fixed order, reproducible | `test_only_changed_lines_are_mutated_in_a_fixed_order` |
| Operator priority per line; every mutant compiles and differs | `test_per_line_keeps_the_highest_priority_operators` |
| Arid lines, annotations, guards, f-strings left alone | `test_arid_lines_and_types_are_left_alone` |
| UTF-8 byte columns | `test_columns_are_utf8_bytes` |
| **Verification**: seeded mutants caught by edge-value tests; same fingerprint on a second run | `test_seeded_mutants_are_caught_by_tests_that_check_the_edges` |
| **Verification**: surviving mutants reported | `test_a_surviving_mutant_is_reported` |
| **Validation**: a new test that asserts nothing is flagged | `test_a_test_that_asserts_nothing_is_flagged` |
| An infinite-loop mutant times out and counts as caught | `test_a_mutant_that_hangs_counts_as_caught` |
| Over budget: n/a, nothing runs | `test_over_budget_is_na_and_runs_nothing` |
| Safety cap: n/a, not partial | `test_the_safety_cap_makes_the_score_na_not_partial` |
| No changed lines; no passing test; other languages | `test_no_changed_lines_to_mutate`, `test_no_passing_test_is_na`, `test_other_languages_are_listed_as_not_measured` |
| Sandbox user | `test_mutants_run_as_the_sandbox_user` (needs passwordless sudo) |
| Sealed evidence; timings excluded | `test_the_evidence_file_is_sealed` |
| Shown on the scorecard; score, gate, fingerprint unchanged | `test_the_scorecard_shows_it_but_score_and_gate_do_not_change` |
| Evidence for another head not shown; `--allow-exec` required | `test_evidence_for_another_head_is_not_shown`, `test_mutate_needs_allow_exec` |

The validation criterion says "on a real PR". The tests use real git history and real pytest runs shaped like an agent PR (new function plus a test that only calls it). Running `forge mutate` on a live PR of one of the owner's Python repos in the sandbox job is the remaining check; see follow-ups.

## Risks

- **Equivalent mutants** survive and look like weak tests. Mitigated by showing the exact change, never gating, and the priority order (boundary first) that favours mutants tests can usually catch. Survival rates should be read across many PRs, not one.
- **Cost.** Each mutant runs the whole trusted suite. Bounded by `max_mutants` (50) and the safety cap (900 s); a large suite will hit the cap and report `n/a` until FRG-06a adds test selection.
- **Flaky tests** fail on a mutant run and count as kills (an overstated score). The oracle excludes tests that fail unmutated; a confirmation run is a follow-up.
- **Python version.** `ast` and `ast.unparse` differ slightly across versions; the version is recorded in the evidence and in its fingerprint.
- **Product code that detects the harness** can still cheat, as for test evidence; [trust-model.md](../trust-model.md) lists this as a residual risk.
- **Installs outside the tree.** A custom setup that installs a copy of the package (not editable) makes every mutant survive. Documented; a sanity mutant that must be killed is a possible check.

## Follow-ups

1. **Wire it into the gate workflow** as a step of the sandboxed tests job, passing `mutation.json` to the score job like the test evidence. Needs a change to `forge-gate.yml` with a `Forge-Test-Change:` trailer and owner review; left out of this PR.
2. **FRG-06a** per-test coverage map: run only the tests that execute a mutant's line, skip mutants on unexecuted lines (report them as "not covered" instead of survived). *Built:* [2026-12-21-per-test-coverage-map.md](2026-12-21-per-test-coverage-map.md). Mutants no passing test executes still count as survived (so the verdicts match a full run) and are marked "no test executes this line".
3. **FRG-06f** fluff confidence from `MutationEvidence.score` and the executed-line ratio.
4. **Calibration evidence.** Add the changed-line mutation score as a column in `forge replay` rows so the proof can test whether low scores predict reverts or fix-forwards. Only if it beats PR size there would a locked spec (e.g. a `test-strength` signal) be proposed, in its own PR.
5. Confirmation run for the oracle (drop flaky tests), incremental reuse of verdicts across pushes, and more languages (Go and TypeScript next).
