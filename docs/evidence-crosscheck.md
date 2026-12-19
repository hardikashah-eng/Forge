# Cross-checking test evidence

[Trusted test evidence](trust-model.md#trusted-test-evidence) comes from a report the test runner writes inside the sandbox. The code under test runs in that same process, so it can reach the report. Forge therefore compares the report with what it can see from outside the run.

## What is checked

After every process of the sandbox user has been killed, Forge checks each language's run:

| Check | Problem it finds |
|---|---|
| Exit status vs report | The test command failed, but the report lists no failing test (a report rewritten to look green, a crash after the report was written, a package or doctest that failed outside any listed test) |
| | The report lists failing tests, but the command exited 0 |
| | The command hit the time limit or was killed, so the report may be partial |
| Report file | It's a link, a pipe or anything else that isn't a regular file; Forge doesn't open it |
| Report hash | The file changed while Forge read it. The SHA-256 of the report the results came from is kept in the evidence as `report_sha256` |
| Expected tests | A test that ran at the merge base has no result at the head (already charged as `test-not-run`); a test the PR adds has no result |

## What happens

| Finding | Effect |
|---|---|
| The head's report contradicts a check | `on_check_error` (block by default), with the reason on the scorecard. The results are still listed |
| The merge base has the same problem | Listed under incomplete evidence, not gated: it was there before the PR |
| New tests that never ran | Listed under incomplete evidence, not gated |

No points change and no locked spec changes: contradictory evidence is a check that couldn't run. `report_sha256` is left out of the evidence fingerprint, because reports contain timings and differ between identical runs. The fingerprint therefore doesn't protect that field.

## If you set your own test command

`tests.run` in `.forge/standards/<language>.yaml` must keep the runner's exit status. `pytest … | tee log` exits with `tee`'s status, so a failing test would look like a contradiction; add `set -o pipefail;` in front. The same goes for `|| true`.

## What it can't catch

Code that writes a complete, plausible report **and** makes the test command exit 0 still passes these checks, because both signals come from a process it runs in. Reports aren't kept next to the evidence yet, so `report_sha256` can't be checked by someone else later. Tests still have network access. Those are the next slices of [roadmap](roadmap.md) step 1, followed by containers or microVMs.
