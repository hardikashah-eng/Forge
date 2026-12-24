# `forge spec verify`: judge a PR against the commit it branched from

Status: **built**. December 24, 2026.

## The bug

`forge spec verify --base origin/main --head <pr>` listed every spec file at the **tip** of the target branch and asked whether the PR head had the same bytes. A PR that is merely behind its target failed:

- a spec the target **added** after the PR branched (a new dimension, a new `<id>.vN.md`) is missing from the PR head, so it was reported as `was deleted`;
- a spec the target **edited** after the PR branched (allowed before a version is locked, as `compliance.v2.md` was) has the older bytes in the PR head, so it was reported as `was modified`.

The Forge gate (`.github/workflows/forge-gate.yml`) runs this against the raw PR head, and a non-zero exit sets the scorecard's gate to `block` with "this PR edits a locked scoring spec". So every open PR that predated a new spec on `main` was blocked for a change it never made, and the message named the wrong cause. `spec/README.md` promises the check fails only "if the PR edits or deletes any spec file that already exists on `main`". The MCP tool `verify_specs` calls the same function and gave the same wrong answer.

## The fix

`spec.verify_immutable` now also finds the merge base of `base` and `head` (the fork point) and, for each spec at the target's tip:

| At the PR head | At the fork point | Result |
|---|---|---|
| same bytes as the tip | any | fine (unchanged) |
| missing | present | **deleted** |
| missing | missing (the target added it later) | fine |
| different from the fork point | present | **modified** |
| same as the fork point (the target edited it later) | present | fine |
| present | missing (the PR has its own copy of a spec the target added later) | **modified** |

These are the cases where merging the PR would change the target's spec: a three-way merge keeps the target's side for any file the PR left as it was at the fork point. When there is no merge base (unrelated histories, a tree for `--base`, a clone too shallow to find one), the tip decides, exactly as before, so the check still fails closed.

## Trade-offs and assumptions

- **One merge base.** `git merge-base` prints one commit even when a criss-cross history has several, the same choice `forge score` makes through `gitutil.merge_base`. Every merge base is a commit on the target branch, so a PR can't place its own edit there.
- **A PR's own copy of a later spec is still flagged** as `modified`, though the merge would conflict anyway. Strict on purpose: the check never passes a spec path whose bytes differ from the target's unless the PR left it as it found it.
- **The docstring of `verify_immutable` is unchanged** to stay clear of an open PR that edits it (#81); a comment in the body states the rule.

## What can change

Only `forge spec verify` (exit 1 → 0 and no violation lines) and the MCP tool `verify_specs` (`ok` false → true), and only for a PR that is behind its target where the target added or edited a spec after the fork point. A PR that edits or deletes a spec it branched with is reported exactly as before. No score, signal, dimension or fingerprint changes.
