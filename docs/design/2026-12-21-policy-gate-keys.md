# Policy gates act as written or are refused

Status: **fixed** (bug fix in policy and gate code, no spec change). December 21, 2026.

## Problem

A dimension's gate thresholds come from its locked spec, and `.forge/policy.yaml` can override them under `dimensions.<id>.gates`. Three ways a team could set a gate that did nothing, with no warning:

1. **Any key was accepted.** `gates` was a free-form map, while the rest of the policy refuses unknown keys. A typo (`review_abov: 30`) or a key from the README's sketch (`review_if_increase_pct: 20`) was stored and never read.
2. **Keys for the other direction were ignored.** `threshold_gate` reads `review_below`/`block_below` for a higher-is-better score and `review_above`/`block_above` for a lower-is-better one. `review_below: 50` on Risk, Breaks or Complexity (all lower-is-better) did nothing.
3. **Policy gates never reached custom dimensions.** `custom_dimensions.score` gated only on the dimension file's own `gates`, so `dimensions.<custom id>.gates` in the policy was ignored, though docs/dimensions.md says a custom dimension "behaves like a built-in one".

A threshold that isn't a whole number was read with `int()`: `review_below: 59.5` acted as 59, so a score of 59 passed. A custom dimension file's own `gates` had the same holes (unknown keys, wrong direction, fractions).

Reproduction on `main` (6e08ca5): `Policy.model_validate({"dimensions": {"risk": {"gates": {"review_abov": 30}}}})` succeeds; a policy with `breaks: {gates: {review_below: 50}}` scores a clean change PASS; a policy with `privacy: {gates: {review_below: 101}}` leaves a custom dimension scoring 100 at PASS.

## Fix

- `policy.gate_problems` lists keys outside `review_below`, `block_below`, `review_above`, `block_above` and thresholds that `int()` wouldn't read as written (fractions, non-numeric strings, booleans). `null` (drop a spec gate) is still allowed. `DimensionPolicy` refuses them when the policy loads, the same path as every other policy mistake (`extra="forbid"`, the evidence-dimension check).
- `dimensions.apply_gates` does what `Dimension.run` did (spec gates with policy overrides on top) and is now used by custom dimensions too. A policy key for the other direction can only be caught here, where the direction is known; it fails closed at the policy's `on_check_error` with a reason and an incomplete note naming the keys that do apply.
- `DimensionFile` refuses the same dead gates in a custom dimension file, which then fails closed like a file that doesn't parse. Its load problems now say which field failed instead of pydantic's "1 validation error" header.

## What can change

Only for repositories whose policy or custom dimension files set gates:

- **Load refusal:** a `.forge/policy.yaml` with an unknown gate key or a fractional or non-numeric threshold no longer loads, so `forge score`, `forge check` and the gate stop with the validation error, as they already do for any other unknown policy key.
- **Any dimension** (Risk, Breaks, Complexity, Maintainability, Readability, Reusability, Scope, Structure, Security, Compliance, and custom ones): a policy gate key for the wrong direction now fails closed at `on_check_error` (BLOCK by default) instead of being ignored. Demoted (informational) dimensions still never gate.
- **Custom dimensions:** policy `gates` now apply, so their gate can move to REVIEW or BLOCK (or back to PASS where the policy loosens with `null`). A dimension file with dead gates now shows as the `custom_dimensions` check error (BLOCK by default) and isn't scored.
- **Scores don't change.** No spec file changes. Fingerprints change only where a gate, reason or the set of dimensions changes as above; a valid policy is stored unchanged.

## Trade-offs and assumptions

- Refusing is stricter than warning. A warning in a CI log is easy to miss, and a gate that a team believes is set is the failure this fixes, so refusal matches how the rest of the policy treats mistakes.
- Wrong-direction keys fail closed per PR rather than at load, because the policy loads before the specs that give each dimension's direction (and custom dimensions' directions live in other files). The cost is that every scored PR shows the error until the policy is fixed; the reason names the keys to use.
- `null` for a wrong-direction key is also refused: it can't drop anything, so it is a misunderstanding of the same kind.
- Numeric strings (`"60"`) are still accepted, because `int()` reads them as written and refusing them would break a policy that works.

## Not fixed here (follow-ups)

- A `dimensions.<id>` entry whose id matches no built-in or custom dimension (a typo in the id) is still ignored. Checking it needs the full list of custom ids at scoring time, a change to `scorecard.py`.
- `forge score --only <custom id>` drops the `custom_dimensions` error result, so an unreadable file doesn't show in that run.
- The README's policy sketch shows gate keys Forge doesn't read (`review_if_increase_pct`, `block_on_new_cycles`, `review_if_fluff_pct`, `allow_declared`); a docs PR should mark them as planned.

## Tests

`tests/test_policy_gate_keys.py`: unknown keys, fractions, booleans and non-numeric thresholds refused at load; valid keys, numeric strings and `null` accepted unchanged; a wrong-direction policy key fails closed and follows `on_check_error`; a right-way key still gates; policy gates apply to a custom dimension; custom files with dead gates fail closed with a message naming the problem; load problems name the failing field. All but the two "still accepted/still applies" controls fail on `main`.
