# score_pr's SARIF reports apply to one call only

Status: **built** (bug fix). December 21, 2026.

Nothing here changes a locked spec, a formula or the CLI. It changes which SARIF reports the MCP tool `score_pr` reads when an earlier call in the same server named some.

## Problem

`score_pr(sarif_paths=[...])` passed the reports to the Security dimension by setting `FORGE_SARIF` in the server's process environment, and never put it back. The MCP server is long-lived: an agent typically keeps one session open and scores several PRs, or several repos, in it. Every later `score_pr` call without `sarif_paths` then read the first call's reports:

- a different PR was scored with another PR's scanner findings (Security score, gate and fingerprint all wrong, and different from what the CI gate posts);
- if the agent had deleted the report (a temporary file), every later call reported "SARIF report … is missing" and Security **blocked**, for a PR that named no evidence at all.

Reproduced on `main` (6e08ca5) through a real stdio session: call 1 with a CodeQL report scores Security 40 / block; call 2 on the same server without `sarif_paths` also scores 40 / block (expected: not measured, pass); after deleting the report, call 3 blocks with "security evidence was named but can't be read".

## Fix

`score_pr` sets `FORGE_SARIF` only around its own `scorecard.score(...)` call, through a small context manager (`_env_for_call`) that restores the previous value, or removes the variable, in a `finally`, so a failed call can't leave it behind either.

| `sarif_paths` | Before | After |
|---|---|---|
| omitted | whatever the last call set, else the server's `FORGE_SARIF` | the server's own `FORGE_SARIF`, if it was started with one |
| `[...]` | those reports, for this and every later call | those reports, for this call only |
| `[]` | no reports, for this and every later call | no reports, for this call only |

## Trade-offs and assumptions

- **Still an environment variable.** The Security dimension reads its evidence from `FORGE_SARIF` (named in its locked spec as `evidence_env`). Passing the paths through the scoring call instead would touch `scorecard`, `Context` and the dimension; the scoped variable fixes the bug with one file. The scope is safe because the MCP server runs synchronous tools one at a time; if tools ever run concurrently in threads, the paths should move into the scoring call.
- **The server's own `FORGE_SARIF` is kept as the default.** An operator who starts the server with trusted reports still gets them when a call omits `sarif_paths`; only per-call values are scoped.
- `forge score --sarif` (`commands/evidence.py`) sets the same variable, but the CLI is one process per run, so nothing leaks there; it is unchanged.

## Tests

`tests/test_mcp_sarif_scope.py`: reports don't reach the next call; a deleted earlier report never blocks; the server's own reports apply when omitted and are restored after an override; `[]` means none for that call; the variable is restored when scoring raises; and the first case again through a real stdio MCP session. All six fail on `main`.
