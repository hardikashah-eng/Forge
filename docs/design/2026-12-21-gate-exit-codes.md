# Gate workflow: read forge's exit codes as forge means them

Status: **built** (bug fix). December 21, 2026.

Nothing here changes a locked spec under `spec/scoring/`, how any dimension scores, or the Forge CLI. Only `.github/workflows/forge-gate.yml` changes, plus a test that runs its steps.

## Problem

Forge commands exit 0 for "yes", 1 for "no" (a finding about the PR) and 2 for bad input (a revision that doesn't resolve, an unreadable file). Two steps of the gate workflow mixed those up.

1. **Score every dimension** blocked on any non-zero status from `forge spec verify` and told reviewers "this PR edits a locked scoring spec". An exit 2, for instance a shallow checkout that lacks the base, or a head ref the job never fetched (see #81), was reported as a locked-spec edit. A gate misconfiguration read as a finding against the PR's author.
2. **Check the agent registry** captured `forge agent check`'s status with `status=$?` and only failed on `-gt 1`. But GitHub runs `run:` scripts under `bash -e`, so the most common "no", exit 1 for an agent that isn't onboarded, ended the step before `status=$?` ran. `out/agent.json` was never written, and the report job said "a registry is configured, but its check produced no result (unreachable or failed)" instead of the registry's own reason. The step also went red as if the registry had broken. `forge registry verify` (exit 1: the registry has problems; exit 2: it can't be read) gave both cases the same message.

## Change

| Step | Exit | Before | After |
|---|---|---|---|
| spec verify | 0 | scores stand | unchanged |
| spec verify | 1 | block, "edits a locked scoring spec" | unchanged |
| spec verify | 2 or other | block, "edits a locked scoring spec" | block, "the gate could not check the locked scoring specs (forge spec verify exited N). This is a misconfiguration of the gate, not a finding about this PR."; `::error` annotation; message also in the step summary |
| agent check | 1 | step ends, no `agent.json`, report says "unreachable or failed" | `agent.json` holds the registry's answer and reason |
| agent check | 2 | step ends, no `agent.json` | `agent.json` records a block, "the agent registry check failed" |
| registry verify | 1 | block, "failed verification" | unchanged |
| registry verify | 2 | block, "failed verification" | block, "could not be read (forge registry verify exited 2)" |

Every path still blocks where it blocked before; only the reason shown changes, except that an un-onboarded agent's step no longer fails.

The block on a spec problem rewrites `out/scorecard.json` only when it holds a JSON object. When `forge score` also failed (the same missing base breaks it), the file is empty; the old script crashed there under `bash -e` and the message was lost. Now the message still goes to `out/scorecard.md` and the step summary, the step still exits with `forge score`'s status, and the report job turns the unreadable scorecard into an error status as before.

## Trade-offs and assumptions

- **Exit 1 still means "locked spec edited".** An uncaught Python exception also exits 1, so a crash in `spec verify` would still read as a spec edit. Telling those apart needs either a distinct exit code in the CLI or matching its output text; both are wider changes, left as a follow-up.
- **Misconfiguration blocks the gate rather than erroring it.** Writing `gate: block` keeps the existing scorecard shape and fails closed; a separate "error" gate value would need changes in `forge post`.
- **Tests run the real step scripts.** `tests/test_gate_workflow_exit_codes.py` pulls each `run:` block out of the YAML and runs it under `bash -e` with a stand-in `forge` and `git` on `PATH`. That tests the shell logic as GitHub runs it, at the cost of depending on `bash` (the tests skip without it) and on step names.
- Assumes GitHub's default shell for `run:` on Linux, `bash -e {0}`; the workflow sets no `defaults.run.shell`.

## Tests

`tests/test_gate_workflow_exit_codes.py`: spec verify 0, 1, 2 and 127; spec verify 2 with no scorecard; agent check 1 and 2; registry verify 1 and 2. Six of the nine fail against the workflow on `main`.

## Follow-ups

- A distinct CLI exit code (or a machine-readable result) for an unexpected crash in `spec verify`, so exit 1 can only mean a real edit.
- The tests job's `forge tests run` step has no exit-code handling of its own; a failure there already leaves the policy to decide via missing evidence (`require_test_evidence`), so it is unchanged here.
