# Risk-profile drift

A reviewed risk profile is right on the day it's reviewed. Code moves on: new hot spots
appear, a module nobody rated starts getting reverted, a directory is deleted.
`forge detect-drift` (MCP `detect_drift`) finds where the reviewed
`.forge/risk-profile.yaml` no longer matches the repository and proposes updates. Like
`propose-profile`, it never changes the live profile: a person reviews the proposal in a PR.

```sh
forge detect-drift                   # report, and .forge/risk-profile.drift.yaml if anything should be raised
forge detect-drift --fail-on-drift   # exit 1 when something should be raised (scheduled job)
```

It reads the profile **as committed** at `--rev` (default `HEAD`), not the working tree, and
compares it with two things.

## What it compares

**A fresh draft.** `propose-profile`'s scan at the same revision (see
[risk-profile.md](risk-profile.md)). For every area and stand-out file in the draft, the
profile's score is its own rule for that pattern if it has one, otherwise the median of what
the profile gives the files the pattern covers.

**The outcome ledger since the review.** PRs merged after the profile last changed (or
`--since`, in epoch seconds) that were reverted (L1) or regression-linked (L2), from
`forge outcomes` without SZZ.

| Finding | When | Proposed |
|---|---|---|
| hot spot | the draft scores it at least `--threshold` (0.2) above the profile | the draft's score |
| reverted | a reverted or regression-linked PR since the review touched a file the profile rates below 0.5 | the profile's score + 0.2 |
| cooled | the draft scores it at least `--threshold` below the profile | nothing: report only |
| stale | a rule matches no file any more (schema, CI and build files count: Risk scores them) | `status: proposed: remove` |

Drift never proposes lowering a score. History can't see why a person rated code as
critical (a rarely touched brake controller is still a brake controller), so cooled areas
are listed for the reviewer to decide.

## The proposal

`.forge/risk-profile.drift.yaml` is the reviewed profile with the raises applied. Each
changed rule has `status: proposed`, `was:` (the reviewed score) and `drift:` (the
finding and its evidence); unchanged rules are untouched. The longest matching pattern
wins, so a rule drift adds (`src/api/**`) would outrank a shorter reviewed rule
(`**/auth*`, `**/*.sql`) for every file both match. Where that would lower a file, the
proposal also pins the file to its reviewed score with an exact-path rule (`drift: kept at
the reviewed score`); every tracked file is checked, not only code. To adopt it, check each changed
rule, remove those three keys, and save it as `.forge/risk-profile.yaml` in a PR. The
command refuses to write the live file.

## Running it on a schedule

Run `forge detect-drift --fail-on-drift` weekly or after each release; a failing run means
there is a proposal to review. The cases it finds also feed the agent qualification suite
(see [validation-plan.md](validation-plan.md)).
