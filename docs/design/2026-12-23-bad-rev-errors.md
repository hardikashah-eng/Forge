# A bad --rev is git's reason and exit 2; an annotated tag scans its commit

Status: **built** (bug fix). December 23, 2026.

No locked spec changes. No score, signal, gate or scorecard changes: only what four
commands and four MCP tools say, and their exit codes, when the revision isn't a commit, and
that the history scan now works at an annotated tag.

## Problem

`forge scan-repo`, `forge propose-profile`, `forge propose-standards` and
`forge detect-drift` take `--repo` and `--rev`. When the revision isn't a commit in the
repository (a typo, a branch not fetched in a shallow CI clone) or `--repo` isn't a checkout,
on `main`:

| Entry point | What happened |
|---|---|
| `forge scan-repo`, `forge propose-profile` | `CalledProcessError` traceback, exit 1 |
| `forge propose-standards` | `CalledProcessError` traceback, exit 1 |
| `forge detect-drift` | "no reviewed .forge/risk-profile.yaml at no-such-rev; run `forge propose-profile`", exit 2 |
| MCP `scan_repo`, `propose_profile`, `propose_standards` | the exception, naming only git's exit status (128), not why |
| MCP `detect_drift` | `{"error": "no reviewed .forge/risk-profile.yaml at this revision; use propose_profile first"}` |

`detect-drift` is the worst of these: it's meant for a scheduled job, and a typo'd revision
read as "this repository has no reviewed profile", which sends a person or an agent off to
draft one that already exists. Exit 1 from a traceback also reads like
`--fail-on-drift`'s "something should be raised" in a job that only checks the exit code.

Separately, an annotated tag (`--rev v1.0`, the usual way to review a release) crashed
`scan-repo`, `propose-profile` and `detect-drift` and their MCP tools with
`ValueError: invalid literal for int()`: `profiling.scan` resolves the name with a bare
`git rev-parse`, which gives the tag object, then reads `git show -s --format=%ct` of it,
which prints the tag's header before the commit's time.

## Fix

Each entry point resolves the revision first with `gitutil.resolve` (the
`rev-parse --verify <rev>^{commit}` that `forge score` already uses). On `GitError`:

- the commands print `forge: <git's reason>` to stderr and exit 2, as `forge score` does;
- the MCP tools return `{"error": "<git's reason>"}`, the shape `detect_drift` already
  uses for a missing profile.

`scan-repo`, `propose-profile` and `detect-drift` (and their MCP tools) then pass the
resolved commit on in place of the name, so an annotated tag scans its commit.
`propose-standards` already resolved `^{commit}` itself and keeps passing the name.

The checks live in the command and MCP modules (`commands/profile.py`, `commands/drift.py`,
`commands/standards.py`, `mcp_tools/profile.py`, `mcp_tools/drift.py`,
`mcp_tools/standards.py`), not in `profiling`, `drift` or `adopt`, so library callers
see no change and the modules open PRs edit stay untouched.

## What could change

- Exit code for a bad `--rev` or non-checkout `--repo`: 1 (traceback) becomes 2 for
  `scan-repo`, `propose-profile` and `propose-standards`; `detect-drift` stays 2 with a
  different message.
- The four MCP tools return an `error` dict in place of raising (three of them) or in place
  of the misleading message (`detect_drift`).
- An annotated tag now works where it crashed. For any other revision (a branch, `HEAD`, a
  sha, a lightweight tag) the resolved commit is the one `profiling.scan` resolved itself, so
  `scan.revision`, the profile, the drift findings and every output are as before.
  `detect-drift`'s "no reviewed profile at <rev>" message still names the revision as typed,
  and stays for a commit that really has no profile.

## Trade-offs and assumptions

- One extra `git rev-parse` per run (milliseconds).
- A revision has to name a commit (`^{commit}`). `propose-standards` already required that;
  `scan-repo` and `propose-profile` passed a bare `rev-parse`, but their next step reads the
  commit's time, which fails for a tree or blob anyway.
- The fix for tags is in the command and MCP layers, not in `profiling.scan` (edited by an
  open PR). A library caller passing a tag name to `profiling.scan` or `drift.detect`
  still hits the crash; a follow-up can resolve `^{commit}` there.
- The MCP tools return an error dict rather than raising, matching `detect_drift`. An agent
  that checks only the MCP `isError` flag sees success with an `error` key; that is
  already true of `detect_drift` today.

## Tests

`tests/test_bad_revision_errors.py`, 16 cases. On `main`'s code, 14 fail (each command and
each MCP tool, for a bad revision and for a directory that isn't a checkout; the commands and
the MCP tools at an annotated tag) and 2 pass (good revisions still work; a commit with no
profile still says so).

## Not fixed here

- `drift._load_live` also returns "no reviewed profile" when `.forge/risk-profile.yaml` is
  a list, and raises on malformed YAML. `drift.py` is edited by an open PR, so that is left
  for a follow-up.
