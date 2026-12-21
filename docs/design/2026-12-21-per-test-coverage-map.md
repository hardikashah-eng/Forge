# Per-test coverage map from the sandbox test run

Status: **built** (backlog FRG-06a, P0, January slice "Risk profiles and anti-gaming"; depends on the FRG-06 fluff design). December 21, 2026.

Nothing here changes a locked spec under `spec/scoring/`. The map is evidence: it is never scored, never gated and never in the scorecard's fingerprint. Two later steps read it: `forge mutate`'s test selection (built here) and the fluff measure (FRG-06c/d).

User docs: [../coverage-map.md](../coverage-map.md).

## Problem

Two features need to know which test executes which line of the PR's code:

- **Mutation testing** ([2026-12-21-mutation-changed-lines.md](2026-12-21-mutation-changed-lines.md)) ran the whole trusted suite once per mutant. With 50 mutants and a ten-minute suite that is more than eight hours, so a real repo hits the 15-minute safety cap and the score is `n/a`.
- **The fluff measure** ([fluff.md](fluff.md)) needs "executed" lines for its reach check and its confidence (`e` = executed added lines ÷ added lines), and "selected tests" for its removal test.

Line coverage for the whole run (Cobertura, LCOV) says *that* a line ran, not *which test* ran it, and it comes from the PR's own CI, which the PR controls.

## The backlog item and the goal it serves

| | |
|---|---|
| Item | FRG-06a "Per-test coverage map from the sandbox test run (Python first)" (P0, ~2 days) |
| Verification | The same PR gives the same test-to-line map in 3 runs |
| Validation | Coverage overhead on the 5 baseline Python repos measured and stated in the PR |
| Feeds | FRG-06c/d (fluff: reach, removal test, confidence), FRG-05 (mutation cost) |
| Goal | The anti-gaming rows of [trust-model.md](../trust-model.md): evidence about tests that is collected by Forge in the sandbox, not reported by the PR |

## Goals and non-goals

Goals:

- A map from test node id to the set of (file, line) it executes, for Python files in the repo, test files excluded; normalized, sorted and sealed with SHA-256, so the same PR gives the same fingerprint.
- Collected in the same trusted run as test evidence: target-branch tests and runner config, trusted commands, optional sandbox user. No extra run when `forge mutate` collects it.
- Handles parametrized tests (each case is its own node), failing tests (still mapped), subprocesses (marked; the limit stated), timeouts (`n/a`, what was mapped is kept) and no tests (`none`).
- `forge mutate` runs each mutant against only the tests that execute its line, with **the same verdicts** as the whole suite.
- No new dependencies: standard library in the plugin, nothing added to `pyproject.toml`.

Non-goals:

- Gating, or a score. Coverage percentage is not a quality signal Forge scores.
- Branch or arc coverage (lines are enough for selection and for fluff's "executed").
- Other languages (Go `-coverprofile` per test, llvm-cov, c8 come per language later).
- Tracing code in child processes.
- Reusing maps across pushes (incremental selection).

## Design

1. **Plugin.** One file, `src/forge/_covmap_plugin.py`, standard library plus pytest, compatible with Python 3.8+ because it runs in the PR's interpreter. Forge copies it next to the run (outside the repo, readable by the sandbox user) and loads it with `PYTHONPATH` and `PYTEST_PLUGINS`, so the trusted test command is unchanged. It starts tracing when pytest imports it, before any `conftest.py`.
2. **Tracer.** `sys.monitoring` LINE events on 3.12+ (a free tool id, unnamed ids first so coverage.py and debuggers keep theirs). Each location reports once per context and is then disabled; `restart_events()` at every context switch turns it back on. Lambdas are also recorded on `PY_START`, because on Forge's own suite some got no LINE event while `settrace` reported them. Before 3.12, or with no free id, `sys.settrace` plus `threading.settrace`. Both give the same lines (a test runs both on one suite and compares; so did 155 of Forge's own tests). If another tool replaces the `settrace` tracer mid-run (pytest-cov before 3.12), the map is `n/a`. Files are kept only when their real path is under the tree and not in `.forge-venv` or `site-packages`; the decision is cached per filename.
3. **Contexts.** A `pytest_runtest_protocol` wrapper switches to a fresh set for each test, from setup to teardown. A `pytest_fixture_setup` wrapper switches to the **shared** set while a fixture wider than function scope is set up, so a session fixture isn't charged to whichever test came first. Everything outside tests (imports, collection) is shared too.
4. **Processes.** An audit hook watches `subprocess.Popen`, `os.system`, `os.exec`, `os.posix_spawn`, `os.spawn`, `os.fork`, `os.forkpty` and `pty.spawn`. Inside a test it marks the test `spawned`; outside any test it marks the session.
5. **Output.** One JSON line per test as it finishes (node id, outcome, spawned, lines), then a session record (Python version, tracer, shared lines, spawned outside tests, whether a settrace tracer was replaced). Appending per test means a run killed by the timeout still leaves the tests that finished.
6. **Assembly** (`forge.covmap`). Forge reads the records after taking the report directory back from the sandbox user, keeps only `.py` files that exist in the prepared tree and aren't tests or runner config, merges repeated node ids (union of lines, worst outcome), sorts everything and derives each test's normalized name the way test evidence does (`TestGrade.test_edges`). Status: `measured`, `none` (no tests ran) or `n/a` (timeout, no session record, tracer replaced, setup failed, runner isn't pytest).
7. **Seal.** SHA-256 of the canonical JSON, timings excluded. The test process runs with `PYTHONHASHSEED=0`.

### Test selection in `forge mutate`

The unmutated run collects the map (or `--coverage-map` supplies one for the same head). The map is used only if it is `measured`, for this head, saw no process started outside tests, and maps every test that passed. Then, per mutant:

| Mutant span | Tests run | Why it can't change the verdict |
|---|---|---|
| any line outside a function body (static, from `ast`) | whole suite | module code, `def` lines, decorators and defaults run on import; any test may depend on them |
| any line that ran in the shared context | whole suite | it ran on import or in a wide fixture |
| function-body lines some passing tests execute | those tests ∪ every `spawned` test | a test that never executes the line can't observe it (except through state left by other tests; see risks) |
| function-body lines no passing test executes | none; `survived` | the full run would execute nothing different |

Selection goes through the plugin too: `FORGE_COVMAP_SELECT` names a JSON list of node ids and the plugin deselects the rest in `pytest_collection_modifyitems`, so the trusted command still doesn't change. If the plugin didn't load in a run, that run is judged as a full run. The verdict rule is the existing one restricted to the selected oracle tests. How tests were picked (`test_selection`, `selection_reason`, `coverage_map`, each mutant's `tests_run`) is left out of the evidence's fingerprint, so a run with the map and one without give the same fingerprint, and a test asserts exactly that.

### Architecture

```mermaid
flowchart LR
  subgraph sandbox ["sandbox job (runs PR code)"]
    prep[testrun.prepare: target-branch tests and config] --> setup[trusted setup]
    setup --> run[trusted test command<br/>+ PYTEST_PLUGINS=forge_covmap_plugin]
    subgraph proc ["test process (PR's Python)"]
      plug[plugin: sys.monitoring or settrace<br/>per-test and shared contexts<br/>audit hook for processes]
    end
    run --> proc
    proc --> jsonl[(coverage.jsonl<br/>one record per test + session)]
    run --> junit[(junit.xml)]
    jsonl --> asm[covmap.fill: filter, merge, sort]
    junit --> asm
    asm --> map[(coverage-map.json, sealed)]
  end
  map --> mut[forge mutate: per-mutant selection]
  mut -->|FORGE_COVMAP_SELECT| run
  map -.-> fluff[fluff FRG-06c/d: executed lines, selected tests]
```

### Where the code lives

Following CONTRIBUTING.md, new modules and no edits to shared files: `src/forge/covmap.py` (model, assembly, run), `src/forge/_covmap_plugin.py` (the plugin), `src/forge/commands/coverage_map.py` (`forge coverage-map`), `src/forge/mcp_tools/coverage_map.py` (`coverage_map`), `tests/test_coverage_map.py`, `docs/coverage-map.md`. `src/forge/mutation.py` and `src/forge/commands/mutation.py` change for selection.

## Overhead

Measured in this PR (Python 3.13, one machine, wall clock):

| Suite | Plain | With the map (`sys.monitoring`) | Overhead | `settrace` fallback |
|---|---|---|---|---|
| Forge's own suite, all 314 tests (159 start processes: git, ruff, venvs) | 499 s and 539 s (two runs) | 508 s | 0.98× of the mean, inside the ±4% run-to-run noise | 613 s, 1.18× (before the per-code cache below) |
| Forge's tests that start no process (155 tests, 3 rounds each) | 21.7 s mean | 22.1 s mean | **1.02×** | 88.5 s (4.1×) at first; 51.1 s (**2.4×**) after caching one line tracer per code object |
| Fixture: 10 functions, 211 tests (`forge coverage-map --overhead`) | 1.22 s | 1.17 s | 0.96× | — |

Both tracers gave identical maps for the 155 in-process Forge tests (about 90,000 test-to-line pairs in `src/`) once one-line lambdas were also recorded on `PY_START`; the test outcomes were identical with and without the plugin in every run. The raw records for Forge's whole suite were 612 KB.

What selection saves, on the fixture above (30 mutants, one per changed line): **420 test executions instead of 6,330** (15× fewer) and 23.9 s instead of 39.7 s wall time, with the same verdicts and the same fingerprint. Wall time falls less than executions because each mutant still pays pytest's start-up and collection.

Still to do: the five baseline Python repos (validation criterion). Run `forge coverage-map --overhead` in the sandbox job on each and record `overhead()`; this environment had no network to fetch them.

## Alternatives considered

| Option | Pros | Cons | Why not now |
|---|---|---|---|
| **coverage.py with `--cov-context=test`** (as fluff.md first proposed) | Mature, branch coverage, a SQLite file per run | Not a Forge dependency, and the test environment's version would decide the result; adding it to the PR's venv changes what the tests run with; contexts don't split out wide fixtures | No new dependencies; the plugin is under 300 lines and its output is exactly the map |
| **pytest-cov / the PR's own coverage report** | Already in many repos | The PR controls its CI and config; whole-run coverage has no per-test attribution | Evidence must come from the trusted run |
| **One process per test** | Exact attribution, no shared state | Startup cost per test (seconds on big suites), changes how tests run | Too slow, and not how the gate runs tests |
| **Static call graph only** | No run at all | Python's dynamic dispatch makes it unsound; misses fixtures and plugins | Used only as the conservative "outside a function body" rule |
| **Pass node ids on the command line for selection** | No plugin needed for selection | Custom test commands may not take extra arguments; argument length limits | The plugin is already loaded; selection by environment works with any pytest command |
| **Treat "no test executes the line" as a new outcome (`not_covered`)** | Clearer than "survived" | Changes the score's denominator and its meaning; verdicts would differ from a full run | Kept `survived` and marked it, so the score is unchanged; fluff can read `tests_run == 0` |

## Testing

`tests/test_coverage_map.py` (real git repos, real venvs, real pytest runs):

| Behaviour | Test |
|---|---|
| **Verification**: same PR, same map and fingerprint in 3 runs | `test_the_same_pr_gives_the_same_map_three_times` |
| Parametrized cases mapped separately; a failing test still mapped | `test_parametrized_cases_and_failing_tests_are_mapped` |
| Import-time and wide-fixture lines go to `shared`, not the first test | `test_import_time_and_wide_fixture_lines_are_shared` |
| Test files and `conftest.py` left out | `test_test_files_and_runner_config_are_left_out` |
| No tests: `none`; other languages: `not_measured` | `test_no_tests_is_none`, `test_other_languages_are_listed_as_not_measured` |
| Subprocess marked `spawned` | `test_a_test_that_starts_a_process_is_marked` |
| Timeout: `n/a`, finished tests kept | `test_a_run_that_times_out_is_na_with_what_was_mapped` |
| `settrace` fallback equals `sys.monitoring`; a replaced tracer is reported | `test_settrace_fallback_gives_the_same_lines`, `test_a_replaced_settrace_tracer_is_reported` |
| Sealed file, timings excluded; CLI needs `--allow-exec` | `test_the_map_file_is_sealed`, `test_coverage_map_needs_allow_exec` |
| Node id naming; function-body rule | `test_node_ids_are_named_as_test_evidence_names_them`, `test_only_function_bodies_can_use_test_selection` |
| **Mutate with the map: same verdicts and fingerprint as the whole suite** (import-time, wide-fixture, covered and unexecuted mutants) | `test_mutate_with_the_map_gives_the_same_verdicts_as_the_whole_suite` |
| A given map is used; one for another head isn't | `test_a_given_map_is_used_and_one_for_another_head_is_not` |
| A mutant only a child process catches is still caught | `test_tests_that_start_a_process_always_run` |
| A process started outside tests turns selection off | `test_a_process_started_outside_tests_means_the_whole_suite` |
| Map and selection as the sandbox user: same map, same verdicts | `test_the_map_and_selection_work_as_the_sandbox_user` (needs passwordless sudo; ran here) |
| Records from the test process are checked: no paths outside the tree, no test files, sane line numbers, repeated node ids merged | `test_records_from_the_test_process_are_checked` |

`tests/test_mutation.py` passes unchanged with selection on by default.

## Risks

- **Order-dependent tests.** A test that fails only because a covering test left state behind isn't selected, so a mutant only it catches would survive with selection and be killed without. Mitigation: `--test-selection full`; a follow-up can confirm survivors with a full run (bounded by the number of survivors).
- **Wide-fixture teardown** is charged to the test it runs in. It affects only teardown code of session or module fixtures; a mutant there that breaks teardown fails that test either way.
- **Code that runs before the plugin** (a pytest plugin the project registers through an entry point) isn't traced. Its module-level lines are covered by the static rule; a function it calls at import would look unexecuted. Rare; stated.
- **Harness-aware code** can tamper with the map from inside the test process, as it can with test results. Worst case it hides coverage, which can only make mutants survive (a weaker mutation score), never pass a gate; [trust-model.md](../trust-model.md) lists harness-aware code as a residual risk.
- **Python versions.** `sys.monitoring` and `settrace` can differ on unusual line tables; both are tested to agree here, and the tracer and Python version are in the sealed map.
- **Overhead on large suites** is not yet measured on the baseline repos (see above).

## Follow-ups

1. Measure overhead on the five baseline Python repos with `forge coverage-map --overhead` in the sandbox job; record it in the validation plan.
2. Wire `forge coverage-map` into the gate's sandboxed tests job beside `forge tests run`, passing the map to `forge mutate`. Needs a `forge-gate.yml` change with a `Forge-Test-Change:` trailer and owner review.
3. FRG-06c/d: fluff reach and removal test read `executed()` and `covering()`; confidence reads `changed_executed / changed_lines`.
4. Collect the map in the existing head run of `forge tests run` (one run fewer in the gate) once the gate wiring exists.
5. Confirmation run for surviving mutants under selection; incremental reuse of maps across pushes; Go and TypeScript maps.
