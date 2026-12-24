# Mutation testing on changed lines

Do the tests notice when the lines a PR changed break? Forge makes small, deterministic changes ("mutants") to the Python lines the PR added or modified, runs the trusted tests once per mutant, and reports which mutants a test caught and which went unnoticed.

It is **evidence, never a gate**. The result is shown on the scorecard; it doesn't change any score, the gate or the scorecard's fingerprint, and no policy setting makes it gate. Design and reasoning: [design/2026-12-21-mutation-changed-lines.md](design/2026-12-21-mutation-changed-lines.md).

```sh
# in a sandbox job: it runs the PR's code, once per mutant
forge mutate --base origin/main --allow-exec --sandbox-user forge-sandbox --out mutation.json

# in the score job: show it on the scorecard
forge score --base origin/main --mutation-evidence mutation.json
```

MCP: `mutation_report(repo_path, base, head, out_path, max_mutants, per_line)` runs it locally as a preview (no sandbox user).

## What is mutated

Only lines the PR added or modified, in Python files that aren't tests or test-runner config (tests are the oracle). Each line gets at most `--per-line` mutants (default 1), picked by this priority, then by column:

| Operator | Change |
|---|---|
| `boundary` | `<` ↔ `<=`, `>` ↔ `>=` |
| `negate-compare` | `==` ↔ `!=`, `is` ↔ `is not`, `in` ↔ `not in` |
| `arithmetic` | `+` ↔ `-`, `*` ↔ `/`, `//` → `*`, `%` → `//`, `**` → `*` (and `+=` etc.) |
| `boolean` | `and` ↔ `or` |
| `drop-not` | `not x` → `x` |
| `negate-condition` | an `if`, `while` or ternary condition → `not (condition)` |
| `return-none` | `return x` → `return None` |
| `constant` | `True` ↔ `False`, `0` ↔ `1` |

Left alone: logging and `print` calls, `assert` and `raise` statements, type annotations, decorators, f-strings, `if TYPE_CHECKING:` and `if __name__ == "__main__":`. A mutant whose file no longer compiles is dropped.

## How it runs

The same way `forge tests run` does ([trust-model.md](trust-model.md#trusted-test-evidence)): the PR's code with the target branch's test files and runner config, the PR's new test files too, setup and test commands from the standards on the policy revision, optionally as an unprivileged sandbox user. Setup runs once, then the unmutated tests once: the tests that pass there are the **oracle**. Then, for each mutant, the file is changed, the tests run, and the file is put back.

| Outcome | When |
|---|---|
| `killed` | an oracle test fails or doesn't report (the mutant broke the run) |
| `timeout` | the run took longer than `--mutant-timeout` (default four times the unmutated run, at least 30 s); counted as caught |
| `survived` | every oracle test still passed |

**Changed-line mutation score** = (killed + timeouts) ÷ (killed + timeouts + survived). It is `MutationEvidence.score` in the evidence file, the number the fluff measure's confidence will read (FRG-06f).

New tests the PR adds that pass but catch **no** mutant are listed: a test that catches nothing on the changed lines isn't evidence for them (the [anti-gaming](trust-model.md) row for meaningless tests).

## Test selection

By default (`--test-selection coverage`) the unmutated run also collects a [per-test coverage map](coverage-map.md), and each mutant runs against only the tests that can notice it:

| The mutated line | Tests run |
|---|---|
| inside a function body, executed by some tests | those tests, plus every test that starts another process |
| inside a function body, executed by no passing test | none: the mutant survives without a run (shown as "no test executes this line") |
| outside function bodies (module or class code, `def` lines, decorators, defaults), or executed on import or in a fixture wider than one test | the whole suite |

A map from `forge coverage-map` for the same head can be passed with `--coverage-map`. The whole suite runs for every mutant when the map is missing or `n/a`, is for another head, misses a test that passed, or saw a process started outside any test; `selection_reason` in the evidence says why. `--test-selection full` turns selection off.

Selection only skips runs that can't change a verdict (barring order-dependent tests, see [Limits](#limits)), so the verdicts, and the evidence's fingerprint, are the same either way (`test_mutate_with_the_map_gives_the_same_verdicts_as_the_whole_suite`). How tests were picked (`test_selection`, `selection_reason`, `coverage_map` and each mutant's `tests_run`) is recorded but left out of the fingerprint, like timings.

## Budget and n/a

| Setting | Default | Over it |
|---|---|---|
| `--max-mutants` | 50 | `n/a`, nothing runs |
| `--per-line` | 1 | (it limits, never fails) |
| `--max-seconds` | 900 | `n/a`, not a partial score |

The budget counts mutants, not seconds, so a slower machine gets the same answer. The wall-clock cap is only a safety net. The budget settings, `--timeout` and `--mutant-timeout` must be at least 1; a smaller value exits 2 before anything runs, because a timeout below a second would time every mutant out, and a timed-out mutant counts as caught. Other `n/a` reasons: no Python test runner, setup failed, no test passed on the unmutated head. With no changed Python source lines the status is `none`. Changed files in other languages are listed as not measured.

## The evidence file

`forge mutate` writes JSON sealed with a SHA-256 fingerprint of its contents, timings and the per-mutant timeout excluded. `forge score --mutation-evidence` refuses a file whose fingerprint doesn't match, and doesn't show evidence for a different head commit.

## Reading a surviving mutant

A survivor is a question, not a verdict. Either a test is missing (e.g. no test at the `>= 90` boundary), or the mutant is **equivalent**: it doesn't change behaviour (e.g. `x < lo` → `x <= lo` in a clamp that returns `lo` either way). No tool can tell the two apart in general, which is one reason the score never gates.

## Limits

- Python and pytest only, for now.
- With test selection, a test that fails only because another test left state behind isn't linked to the mutated line, so a mutant it alone would catch can survive. `--test-selection full` rules this out.
- Product code must be imported from the working tree (the default setup's editable install does this). A setup that installs a copy elsewhere would make every mutant survive.
- A flaky test that fails on a mutant run counts as a kill.
