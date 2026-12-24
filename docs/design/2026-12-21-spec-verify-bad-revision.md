# `forge spec verify`: a revision that doesn't resolve is an input error

Status: **built** (bug fix). December 21, 2026.

Nothing here changes a locked spec under `spec/scoring/` or how any dimension scores.

## Problem

`forge spec verify --base B --head H` lists the spec files at `B`, then looks each one up as `H:<path>`. When `H` doesn't resolve (a typo, or a ref the CI job never fetched), every lookup misses, so every locked spec was reported as "was deleted" and the command exited 1, the gate-tripped code. A CI misconfiguration then read as someone deleting the locked specs, and the PR was blocked for the wrong reason. The MCP tool `verify_specs` returned `ok: false` with the same false list.

`--base` already failed as an input error (exit 2) because `git ls-tree` refuses a bad revision, but its message ("cannot list spec files at …") didn't say the revision was the problem.

## Change

`spec.verify_immutable` now checks both revisions first with `git rev-parse --verify --quiet <rev>^{tree}` and raises `SpecError("<role> revision '<rev>' does not resolve to a commit or tree in <repo>")` when either fails. The CLI already maps `SpecError` to stderr and exit 2, so `cli.py` is unchanged; the MCP tool surfaces it as a tool error instead of a false violation list.

`^{tree}` (not `^{commit}`) keeps every input that worked before working: commits, branches, tags and bare tree IDs.

## Behaviour

| Input | Before | After |
|---|---|---|
| `--head` typo'd or unfetched | every spec "was deleted", exit 1 | input error on stderr, exit 2 |
| `--base` typo'd or unfetched | "cannot list spec files at …", exit 2 | "base revision … does not resolve", exit 2 |
| Real edit or deletion | listed, exit 1 | unchanged |
| No spec change | exit 0 | unchanged |

## Trade-offs and assumptions

- Two extra `git rev-parse` calls per run; negligible next to one per spec file.
- The gate workflow (`.github/workflows/forge-gate.yml`) still treats any non-zero status from `spec verify` as "this PR edits a locked scoring spec". With this fix, a misconfigured ref is at least distinguishable in `out/spec.txt`; telling exit 2 apart in the workflow is a follow-up, in a PR of its own with a `Forge-Test-Change` trailer.

## Tests

`tests/test_spec_verify_revisions.py`: bad `--head` and bad `--base` raise `SpecError` naming the revision; the CLI exits 2 on a typo'd head without listing any spec as deleted; a real deletion still exits 1; a tree ID still counts as a revision.
