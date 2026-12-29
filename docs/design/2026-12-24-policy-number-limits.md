# Policy numbers that loosen the gate are refused at load

Date: 2026-12-24. Status: proposed.

## Problem

`.forge/policy.yaml` accepted any integer for the Compliance caps and repeat costs, and any
float, NaN included, for `auto_approve.max_criticality`. Three of those values made Forge do
something other than what the file says, always in the loosening direction:

- **Negative caps.** Compliance takes `min(points, cap)` per tier. With `cosmetic: -30` and
  `hygiene: -30`, a PR with one unformatted file scored **160** on `main`: the caps were
  added back as negative penalty. A negative `integrity` cap is subtracted from the defect
  tier even when no integrity finding exists, so `integrity: -40` erased four type errors.
- **Negative repeat costs.** `repeats.then: -3` made every repeat of a finding raise the score.
- **NaN criticality.** `auto_approve` holds a path back when `criticality > max_criticality`.
  Nothing is greater than NaN, so `max_criticality: .nan` let a path with criticality 1.0
  qualify for auto-approval. With the default 0.3 the same PR is held for a person.

## Decision

Refuse these values when the policy loads, the same path as every other policy mistake
(`extra="forbid"`, the evidence-dimension check):

- `caps.cosmetic`, `caps.hygiene`, `caps.integrity`, `repeats.full` and `repeats.then` must
  be `>= 0` (pydantic `Field(ge=0)`).
- `auto_approve.max_criticality` must not be NaN (a model validator). `.inf` still loads and
  means "no criticality limit", which is what it says.

## What can move

Only repos whose policy holds one of the refused values. For them, `forge score`,
`forge check` and the gate stop with the validation error instead of scoring. Every policy
that loads today with non-negative caps and repeats and a numeric `max_criticality` loads
unchanged, and its scores, gates, fingerprints and auto-approval decisions do not change.
No spec, dimension formula, tier classification or approval rule changes.

## Alternatives

- **Clamp to 0 and warn.** A warning in a CI log is easy to miss, and a team that wrote
  `-30` believed it meant something. Refusing names the setting.
- **Refuse `.inf` too.** It acts as written ("no limit"), so refusing it would break a
  policy that works.

## Follow-ups

- `review_approval.min_approvals` accepts 0 or negative values, which pass REVIEW with no
  approval. It sits in `ApprovalPolicy`, which an open PR is changing; left for later.
- A NaN `score` in `.forge/risk-profile.yaml` has the same comparison hole in auto-approval
  and in Risk/Breaks. That is read in other modules, not the policy.
- `gate.review_below: true` loads as 1 (pydantic reads a bool as an int).
