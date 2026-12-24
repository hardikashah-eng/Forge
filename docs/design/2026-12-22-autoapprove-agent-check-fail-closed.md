# Auto-approval reads the agent registry check fail closed

Status: **built**. December 22, 2026. Bug fix; no spec under `spec/scoring/` changes.

## Problem

`autoapprove.for_pr` decides whether an agent's PR may be auto-approved from the agent registry check (`out/agent.json`, written by `forge agent check --json` or by the gate workflow). On `main` it read that check with plain truthiness:

```text
author = "agent" if agent_check.get("agent") else "person"
allowed = bool(agent_check.get("allowed"))
```

Three ways that fails open:

1. **A non-boolean `allowed`.** `"false"`, `"no"`, `"0"`, `1` or any non-empty list or object counts as allowed, so an agent the registry did not clear could qualify for auto-approval (in `approve` mode, Forge would approve its commit).
2. **An unregistered bot counts as a person.** For a login the registry doesn't know, `forge agent check` writes `"agent": null`, with `"allowed": true` when the registry's `unregistered_agent` is `pass`. Auto-approval then took the author for a person, so under `authors: people` or `authors: anyone` an unregistered bot's PR qualified. [auto-approval.md](../auto-approval.md) says an agent must be onboarded in the registry to qualify.
3. **A check that isn't a JSON object** (a list, string or number passed by a direct caller) crashed `for_pr` with `AttributeError`. `forge post` already drops non-objects before this point, so this case only affects direct callers.

## Fix

A new public helper, `autoapprove.author_of(agent_check, author_type)`, returns the author kind and whether an agent author is allowed. `for_pr` calls it in place of the inline reads:

- An agent is allowed only when `allowed` is the JSON `true` **and** `agent` names a registered agent (a non-empty string).
- A `Bot` author is an agent even when the check names none.
- A check that isn't a JSON object counts as an agent that isn't allowed.
- With no check, the rule is unchanged: a `Bot` is an agent that isn't allowed, and anyone else is a person.

`decide`, the policy, the gate and `platform_post.agent_gate` are unchanged. Open PR #146 makes `agent_gate` fail closed on the same malformed values. This change keeps auto-approval safe on its own, whatever the gate did.

The risk budget is not read here. `agent_gate` enforces it by raising the gate before auto-approval runs, and `decide` needs a PASS gate.

## What can move

Only the auto-approval decision (the scorecard's auto-approval note, its `qualifies=` tag, and in `approve` mode whether Forge approves). Each change goes from qualified to held:

| Check | Author type | Policy `authors` | Before | After |
|---|---|---|---|---|
| `allowed` not JSON `true` (e.g. `"false"`, `1`) | any | `onboarded_agents`, `anyone` | qualified | held |
| `agent: null`, `allowed: true` (unregistered, `unregistered_agent: pass`) | `Bot` | `people`, `anyone` | qualified | held |
| not a JSON object (direct callers only) | any | any | crashed | held |

No score, dimension, gate level, fingerprint or commit status changes. A person's PR (`User`, `agent: null`) and an onboarded agent's PR (`allowed: true` with an agent name) decide as before.

## Tests

`tests/test_autoapprove_agent_check.py`, 25 cases. On `main`'s `autoapprove.py`, 23 fail and 2 pass. The 2 that pass are controls: an onboarded agent with JSON `true`, and a person under `authors: people`. The 23 failures:

- 10 qualify when they should be held.
- 3 crash.
- 10 call `author_of`, which doesn't exist on `main`.

All 25 pass with the fix, and so do the 20 existing tests in `tests/test_autoapprove.py`.

## Trade-offs and assumptions

- **Stricter than truthiness.** A registry that writes `allowed: 1` or `"true"` stops getting auto-approvals. `forge agent check` writes a JSON boolean, so only a hand-made or foreign check is affected.
- **GitHub's `Bot` type is trusted** to mark agents. A person who declares an agent in a commit trailer but isn't a registered agent still counts as a person, as before, because `agent.json` can't tell that case apart.
- **Fewer auto-approvals for unregistered bots.** They now always need a person, even under `authors: anyone`. Register them to let them qualify.
