# `forge agent show`: gate counts that add up

Status: **built** (bug fix). December 24, 2026.

## The bug

`forge agent show` ends with a summary of the agent's track record:

```text
Track record: 4 merged PR(s): 1 pass, 0 review, 1 block
```

It counted only lines whose `gate` is `pass`, `review` or `block`. A line recorded by `forge agent record` from a file that wasn't a scorecard (the effort JSON passed as `--scorecard`, or a scorecard with no `gate`) has `"gate": null` or no gate. The track is append-only, so such a line stays for good, and the summary then lists four merged PRs but accounts for two. A line that is valid JSON but not an object (`[]`, `null`) crashed the command with an `AttributeError` traceback.

## The fix

The counts move to a small helper, `_gate_counts` in `src/forge/cli_agents.py`. It counts the three gates as before and, only when some lines have none of them, adds `N with no gate recorded`. A line that isn't a JSON object counts as one with no gate. A track where every line has a gate prints exactly what it printed before.

```text
Track record: 4 merged PR(s): 1 pass, 0 review, 1 block, 2 with no gate recorded
```

## What could move

- The last line of `forge agent show` (text output), only for tracks with gate-less or non-object lines.
- Not `forge agent show --json`, `forge agent compare`, `forge agent check`, any scorecard, score, gate or fingerprint.

## Trade-offs and assumptions

- An unexpected gate value (say `"warn"`) is counted under "no gate recorded" rather than shown by name. Forge only ever writes `pass`, `review` or `block`, so the extra wording isn't worth it.
- Refusing such lines when they are written is a separate change to `registry.track_line`; this fix is about reading tracks that already have them.
- `forge agent compare` still reads `t.get("gate")` for its "Blocked at gate" row, so a non-object line would still crash it. Its lines are touched by another open PR, so that is left as a follow-up.
