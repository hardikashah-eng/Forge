# A malformed scorecard is no verdict, not a crash

Status: **built**. December 24, 2026.

## Problem

`forge post`, `forge post-gitlab` and `forge post-bitbucket` read the scorecard JSON with `platform_post.read_card`. Its docstring promises that "a missing or malformed card is no verdict", which `github.status_for` turns into an **error** status ("Forge could not score this PR; see the run log").

On `main` that promise held only for unreadable JSON and a missing `gate` key. Other malformed cards crashed the post with a traceback before any status was set:

| Scorecard file | On `main` |
|---|---|
| `[]`, `"pass"`, `5`, `true`, `null` | `TypeError` in `read_card` |
| `{"gate": "pass", "dimensions": "risk"}` or `[1]` | verdict read, then `AttributeError` in `risk_of` |
| `{"gate": "pass", "dimensions": {...}}` | verdict read, then `AttributeError` in `risk_of` |
| a Risk score of `"high"` | verdict read; `TypeError` in the agent gate when the registry sets a risk budget |
| a file that exists but can't be read | `OSError` in `read_card` |

A crash leaves the commit with no Forge status at all, and the run log shows a Python traceback instead of Forge's own message.

## Change

`read_card` now treats the card as malformed (`(None, {})`) unless it is a JSON object with a `gate`, its `dimensions` (if present) are a list of objects, and the Risk score (if present) is a whole number or `null`. It also catches `OSError` while reading. The check lives in a new private helper, `_well_formed`.

Nothing else changes: a well-formed card reads exactly as before, `risk_of` and the agent gate are untouched, and `status_for(None)` still maps no verdict to an error status that fails the run.

## Trade-offs

- A Risk score that is a string, a boolean or a float now makes the whole card malformed, so the post sets an error status instead of the card's gate. `forge score --json` writes `int | None` for every score, so only a hand-edited or foreign card hits this. Failing closed (error) is safer than skipping the risk-budget check.
- Only the shape that the post itself relies on is checked. This is not a schema validation of the whole scorecard.
