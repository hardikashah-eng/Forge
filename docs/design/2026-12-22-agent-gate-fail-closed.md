# Agent-registry gate fails closed on a malformed check result

Date: 2026-12-22. Status: proposed.

## Problem

`platform_post.agent_gate` (used by `forge post`, `forge post-bitbucket` and
`forge post-gitlab`) reads the JSON written by `forge agent check --json`. It
assumed that JSON was a well-formed object:

- JSON that is not an object (`[]`, `"x"`, `null`) raised `AttributeError` on
  `check.get`.
- A `risk_budget` that is not a number (`"lots"`, `Infinity`) raised
  `ValueError` or `OverflowError` from `int(budget)`.
- A refusal whose `gate` is not `pass`/`review`/`block` (say `"deny"`) was
  returned as the gate, and `github.status_for` then raised `KeyError`.
- `allowed` was read for truthiness, so the string `"false"` allowed the PR.

A crash leaves no status and no comment, so the reason never reaches the PR;
the `"false"` case was a silent fail-open.

## Decision

Validate the check result in two private helpers and block with a clear note
whenever it is malformed:

- not a JSON object, or unreadable (including undecodable bytes) → block;
- only a JSON `true` in `allowed` allows;
- an unknown refusal level is treated as `block`;
- a `risk_budget` that is not a whole number (`true` included) → block, with
  a note naming the value. Numeric strings such as `"30"` and floats such as
  `30.0` still work, as `int()` accepted them before.

The well-formed paths are unchanged.

## Trade-offs

- Strictness on `allowed`: a hand-written check with `"allowed": 1` now
  blocks. `forge agent check --json` always writes a JSON boolean, so only
  hand-made files are affected; failing closed is the safer default.
- `forge auto-approve` reads `allowed` with `bool()` in `autoapprove.py`;
  that is left alone here and listed as a follow-up.
