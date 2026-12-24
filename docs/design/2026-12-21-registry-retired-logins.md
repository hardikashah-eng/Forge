# Agent registry: a retired agent's logins are free for its successor

Status: **built**. December 21, 2026. Changes `src/forge/registry.py` only; no locked spec changes.

## The bug

`forge agent onboard` refuses a retired agent with "register it under a new name". But the bot
account the agent's PRs come from (`--login`) usually stays the same, and `register()` treated
every login in the registry as taken, retired agents' included. So the advice could not be
followed: the new name was refused with "logins already belong to another agent", and the only
way out was a new bot account.

`check()`, the gate's lookup, had the matching flaw: it took the first agent (in name order)
whose identity lists the login. Once a successor can hold a retired agent's login, an
alphabetically earlier retired agent would win the lookup, and the successor's PRs would be
blocked as "retired" even after it was onboarded.

## The fix

- `register()` ignores the logins of retired agents when looking for clashes. Logins of
  registered, onboarded, rejected and suspended agents stay taken: a suspended or rejected agent
  can still be requalified under its own name.
- `check()` looks up holders through `_login_holders()`, which puts agents that aren't retired
  first, so the successor's own record decides (its status, expiry, version and tier).
- If two agents that aren't retired hold the same login (two registry PRs merged in a race; each
  passed `register()` on its own branch), `check()` blocks and names both, instead of silently
  picking the first.

## What gating can change

- A successor registered on a retired agent's login: its PRs now follow its own record (pass
  when onboarded) instead of being blocked as the retired agent. This is the intended loosening.
- A login only retired agents hold: still blocked, as before.
- A login held by two live agents: now always blocked (before, whichever sorted first decided,
  which could pass). This only tightens.
- Nothing else changes: unknown logins, suspended, rejected, expired and wrong-version agents are
  handled exactly as before.

## Trade-offs and assumptions

- Retirement is final in the registry (`change_status` refuses to un-retire, `onboard` refuses a
  retired agent), so freeing its logins can't let it come back on a login someone else now holds.
- `forge registry verify` does not yet flag a login held by two live agents; the gate blocks such
  a login, and a verify rule is left as a follow-up (it would start failing registries that
  already hold such a pair).
