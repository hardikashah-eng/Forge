# The action's compliance step when `forge check` gives no verdict

Status: **built** (bug fix). December 24, 2026.

No locked spec changes. No score, gate rule or `forge` command changes; only the summary code in the composite action's `Score compliance` step (`action.yml`).

## Problem

The step runs `forge check ... --json > forge-verdict.json`, saves the exit status, then runs a short Python script that reads the file, writes the step summary and the `gate`/`score` outputs, and finally exits with forge's status.

When `forge check` stops before it has a verdict, it prints its reason to stderr and exits 2 with nothing on stdout: an unknown or unfetched base/head revision (`GitError`), or bad input such as a non-numeric `review-below` (argparse). The file is then empty, `json.load` raises, and because the step runs under `set -e` the script dies there:

- the log ends in a `JSONDecodeError` traceback, below (and drawing the eye away from) forge's own one-line reason;
- the step exits **1**, not forge's **2**, so a workflow can't tell "the gate failed the PR" (1) from "forge could not run" (2);
- the step summary is empty.

The step did fail, so no PR got through; the bug is the misleading log, summary and exit status.

## Change

The script now gets forge's status as `FORGE_STATUS`. If the file can't be read or isn't a valid verdict, it writes a short "Forge exited with status N without a verdict; see the step log." section to the step summary, prints the same line to stderr, and exits with forge's status, or with 1 if forge somehow exited 0. The `gate` and `score` outputs stay unset, as before. When a verdict is there, nothing changes.

## Gates and outputs

- A run that ended without a verdict still fails; its exit status is now 2 (forge's) instead of 1.
- If forge ever exited 0 without writing a verdict, the step still fails (exit 1), as it did before.
- Runs with a verdict: same summary, outputs and exit status as before.

## Trade-offs and assumptions

- Any unreadable or invalid file is treated as "no verdict", including a verdict from an incompatible Forge version. That run still fails, with the status forge returned.
- The step does not try to explain why forge stopped; forge's own stderr line, just above, does that.
- The `forge check` invocation and the `review-below` input are left alone.

## Tests

`tests/test_action_no_verdict.py` runs the step's shell exactly as written in `action.yml`, under `bash --noprofile --norc -eo pipefail` as GitHub does, with a stand-in `forge`. Six cases: no verdict with exit 2 (empty and non-JSON stdout), no verdict with exit 0, and a pass, review and block verdict. On `main`, three fail: both exit-2 cases (exit 1 with a traceback) and the exit-0 case (the step fails, but the summary says nothing).
