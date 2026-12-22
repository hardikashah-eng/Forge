# `forge explain` explains the score `forge score` posted

Status: **built** (bug fix). December 22, 2026.

Nothing here changes a locked spec, a formula, a score or a gate. It adds the evidence options `forge score` already has to `forge explain`, and `test_evidence_path` to the MCP tool `explain_score`, so an explanation scores the same inputs as the scorecard it explains.

## Problem

A dimension's score depends on three inputs besides the two revisions and the policy: trusted test evidence (`--test-evidence`, from `forge tests run`), SARIF reports for Security (`--sarif`, through `FORGE_SARIF`) and `--allow-exec` (Rust's clippy). `forge score` takes all three; `forge explain` took none of them, and `explain_score` took only `allow_exec`.

So the explanation of a gated score described a different score. Reproduced on `main` (25101e9) with a PR that breaks `add()`, scored with sealed evidence in which `test_add` passes at the merge base and fails at the head:

| | Compliance | Findings |
|---|---|---|
| `forge score --test-evidence ev.json` | 75, BLOCK | `test-failed: test test_add fails (it passes at the merge base)` |
| `forge explain compliance` | 100 | none |
| `forge explain compliance --test-evidence ev.json` | argparse error, exit 2 | |

The same held for Security: `forge score --sarif codeql.sarif` blocks on a critical finding on an added line, while `forge explain security` could only say "not measured". The README presents `explain` as the way to see how a posted score was calculated, and the MCP server's instructions tell agents to call `explain_score` for any low dimension, so a reader following that advice was shown a 100 with no findings for a dimension the gate had blocked.

## Fix

- `forge explain` takes `--allow-exec`, `--test-evidence` and `--sarif`, with the same meaning as on `forge score`, and passes them to `scorecard.score`. `--sarif` sets `FORGE_SARIF` the way `commands/evidence.py` does for `forge score` (one process per run, so nothing leaks).
- MCP `explain_score` takes `test_evidence_path`, loaded the way `score_pr` and `check_compliance` load it.

Without the new options, both behave exactly as before.

## Trade-offs and assumptions

- **Options, not hooks.** `forge score`'s `--sarif` comes from a discovered module through `add_score_options` / `before_score`. Calling those hooks for `explain` would hand it every future score-only option and side effect (comments, extras), so `explain` names the three scoring inputs itself. A future option that changes a *score* would need adding here too; options that only add Markdown don't.
- **The explanation still trusts what it is given.** Evidence is matched to the exact base and head (as for `forge score`), and a file whose fingerprint doesn't match its contents is refused with the same error.
- **`explain_score` gets no `sarif_paths` yet.** `score_pr`'s `sarif_paths` currently sets `FORGE_SARIF` for the rest of the server's life; an open PR (#75) scopes it to one call with a helper. Adding the same parameter to `explain_score` before that merges would copy the leak, so it is left as a follow-up that reuses #75's helper.
- `cli.py` and `mcp_server.py` are shared files; the edits are a few added lines in `_parser()`'s explain block, `_explain()`'s scoring call and `explain_score()`, placed clear of the lines open PRs change.

## Tests

`tests/test_explain_evidence.py`: Compliance explained with the evidence has the scorecard's score and its test-failed finding; without evidence the explanation is unchanged; Security explained with `--sarif` has the scorecard's score and finding; `--allow-exec` reaches the scorer; MCP `explain_score` with `test_evidence_path` matches `score_pr`'s Compliance result. The four that use the new options fail on `main`.
