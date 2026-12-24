# Custom dimensions: their definition is their file, not a locked spec

Status: **built**. Bug fix, December 21, 2026. No locked spec changes.

## Problem

A custom dimension's result records `spec_path = ".forge/dimensions/<name>.yaml"`: its file in the trusted policy revision. Three places treated every `spec_path` as a locked spec under `spec/`:

| Where | What happened on `main` |
|---|---|
| `forge changeset` / `score_change_set` | `spec.load(".forge/dimensions/…")` raised `SpecError`, so any change set whose members have an active custom dimension crashed, although [dimensions.md](../dimensions.md) says custom dimensions aggregate across repos with their own `aggregate:`. |
| `explain_score` with `include_formula` (MCP), `forge explain --formula` (CLI) | the same `SpecError` instead of the definition. |
| Every PR scorecard and `explain` output | the footer read "Formula: `spec/.forge/dimensions/privacy.yaml` …, locked.", a path that doesn't exist, calling a reviewed policy file a locked spec. |

## Fix

Three helpers in `scorecard.py` (no open PR edits it):

- `is_custom(spec_path)`: the path is under `.forge/dimensions/`.
- `definition(repo, policy_revision, result)`: a built-in's locked spec, as before; for a custom dimension, the file read from git at the scorecard's `policy_revision`, refused (`SpecError`) unless its SHA-256 is the one the result recorded. So the text shown is exactly the file that scored it, even after the target branch moves on.
- `declared(repo, policy_revision, result)`: the dimension's own settings: the locked spec's params, or the custom file's fields (`aggregate`, `gates`). The change set reads `aggregate` and `gates` from it, as it already did from built-in specs.

The report footer for a custom dimension now reads "Defined in `.forge/dimensions/<name>.yaml` (v1, sha256 …) in the policy revision." Built-in footers are unchanged, byte for byte.

When change-set members define the same custom dimension differently (their files' SHA-256 differ), the set aggregates with the first member's definition, the same member whose title and direction it already uses, and says so in the dimension's reasons.

## What can change

- Change sets with a custom dimension now produce a result instead of crashing. Built-in dimensions aggregate exactly as before.
- The scorecard Markdown (PR comment, `forge score`, `forge explain`) differs only in a custom dimension's footer line. The scorecard JSON and its fingerprint are unchanged.
- No dimension score, gate or locked spec changes.

## Trade-offs and assumptions

- Reading the definition needs the repository and the policy revision, so it goes through git after scoring rather than through the scoring context, which is gone by then. A shallow clone missing the policy revision gets a clear `SpecError`, like a missing locked spec.
- Differing member definitions are reported, not refused. Refusing would block every change set across repos whose policies drift slightly; the reason line makes the choice visible.

## Follow-ups

- `forge explain <custom-id>` still answers "unknown dimension", because its check lists built-ins only. The fix is one line in `cli._explain`, which PR #76 edits; it should follow #76.
- `get_formula` (MCP) and `list_dimensions` cover built-ins only.
- `custom_dimensions.load` records `spec_path` with the platform's separator (`str(Path)`), so a Windows run would record `.forge\dimensions\…` and a different fingerprint. That line is in PR #78's hunk; fix it after #78 merges.
