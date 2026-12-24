# Per-test coverage map

Which lines of the PR's code does each test execute? `forge coverage-map` runs the trusted tests once with a small pytest plugin and records, for every test, the repo lines that ran. Two things read it:

- **`forge mutate`** runs each mutant against only the tests that execute its line, instead of the whole suite ([mutation-testing.md](mutation-testing.md#test-selection)).
- **The fluff measure** (FRG-06c/d, [design/fluff.md](design/fluff.md)) needs to know which added lines a test executes.

It is **evidence, never a gate**: nothing reads it into a score, the gate or the scorecard's fingerprint. Python and pytest only, for now. Design and reasoning: [design/2026-12-21-per-test-coverage-map.md](design/2026-12-21-per-test-coverage-map.md).

```sh
# in a sandbox job: it runs the PR's tests once
forge coverage-map --base origin/main --allow-exec --sandbox-user forge-sandbox --out coverage-map.json

# reuse it for mutation testing on the same head
forge mutate --base origin/main --allow-exec --sandbox-user forge-sandbox \
  --coverage-map coverage-map.json --out mutation.json
```

`--overhead` also runs the tests once without the plugin and records both times, to measure what the tracing costs on your suite. MCP: `coverage_map(repo_path, base, head, out_path)` runs it locally as a preview (no sandbox user) and lists the changed lines no test executes.

## How it runs

The same way `forge tests run` does ([trust-model.md](trust-model.md#trusted-test-evidence)): the PR's code with the target branch's test files and runner config, the PR's new tests too, setup and test commands from the standards on the policy revision, optionally as an unprivileged sandbox user. Forge adds three environment variables to the test command: `PYTHONPATH` and `PYTEST_PLUGINS` load its plugin (copied next to the run, outside the repo), and `PYTHONHASHSEED=0` keeps set and dict order the same from run to run.

`--timeout` (seconds for setup and each run, default 1800) must be at least 1; a smaller value exits 2 before anything runs, instead of timing every step out and reporting `setup failed (124)`.

The plugin is one file of standard-library Python (`src/forge/_covmap_plugin.py`) that runs inside the test process on any Python from 3.8:

| Python | Tracer |
|---|---|
| 3.12 and later | `sys.monitoring` line events, turned off after the first hit per test and back on at the next test |
| before 3.12, or when every monitoring tool id is taken | `sys.settrace` |

Tracing starts when pytest imports the plugin, before any `conftest.py` loads.

## What the map holds

| Field | Meaning |
|---|---|
| `tests` | one entry per pytest node id (each parametrized case is its own), sorted: its normalized name (as test evidence spells it), outcome, whether it started another process, and the lines it ran by file, sorted |
| `shared` | lines that ran outside any test: imports, collection, and fixtures wider than one test (module, class, package or session scope). A change there can affect any test |
| `spawned_outside_tests` | a process was started outside any test (a server fixture, say), so some tests may run code the map can't see |
| `unmapped` | tests the runner reported that have no record (a collection error, for example) |
| `changed_lines`, `changed_executed` | the PR's added or modified Python source lines, and how many of them a test executes |
| `not_measured` | changed code files in other languages |

Lines are attributed to the test that is running when they execute, from its setup to its teardown. Only `.py` files inside the repo are kept, and never test files (`tests.paths` and `tests.trusted` in the standards) or test-runner config such as `conftest.py`: tests are the oracle, not the code under test. The virtualenv the default setup creates (`.forge-venv`) and anything under `site-packages` are left out.

| Status | When |
|---|---|
| `measured` | the run finished and the plugin reported |
| `none` | no tests ran |
| `n/a` | the run timed out (the tests mapped before it stopped are kept), the plugin didn't report (the test command doesn't run pytest in that process), setup failed, or the runner isn't pytest |

## The evidence file

JSON sealed with a SHA-256 fingerprint of its contents, timings (`seconds`, `baseline_seconds`) excluded. The same PR gives the same fingerprint: `tests/test_coverage_map.py` runs one PR three times and compares. `forge mutate --coverage-map` refuses a file whose fingerprint doesn't match, and doesn't use a map for a different head.

## Limits

- **Other processes aren't traced.** A test that starts a subprocess, forks or talks to a server it started is marked `spawned`; the child's lines are missing from the map. `forge mutate` always runs spawned tests, and doesn't select tests at all when a process was started outside any test.
- **Fixtures wider than a test** are charged to `shared` when they're set up. Their teardown runs inside whichever test comes last and is charged to that test.
- **Order-dependent tests.** A test that only fails because an earlier test left state behind isn't linked to the lines that left it.
- pytest only, run in the test command's own process (`python -m pytest`, `pytest`). A command that resets `PYTHONPATH` or runs pytest through another tool may not load the plugin; the map is then `n/a` and nothing else changes. Untested with `pytest-xdist`.
- A test command that already uses `sys.settrace` (pytest-cov's default) on a Python before 3.12 would conflict; on 3.12 and later Forge uses its own `sys.monitoring` tool id.
- Overhead: about 2% with `sys.monitoring` on Forge's own suite, about 2.4× with the `settrace` fallback (Pythons before 3.12); details in the [design record](design/2026-12-21-per-test-coverage-map.md#overhead). It still has to be measured on the five baseline Python repos.
