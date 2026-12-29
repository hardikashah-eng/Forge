# Refuse `forge linked-merge --min-approvals` below 1

## Problem

`forge linked-merge` holds each member PR's *Forge linked merge* status until every member
is approved, green and mergeable. A member counts as approved when
`len(approved_by) >= Rules.min_approvals` (`linked_merge.evaluate`, through
`need = rules.min_approvals - len(s.approved_by)`).

The command parsed `--min-approvals` with `type=int`, so `0` and negative values were
accepted. With `--min-approvals 0`, `need` is never positive: a set whose members nobody
has reviewed is **ready**, and `--post` sets **success** on every member's status, the
status that branch protection is told to require. `--min-approvals -1` (a common way to
write "no limit") does the same.

Reproduced on `main` with stubbed GitHub data (two open, green, mergeable PRs, no
reviews): `forge linked-merge verdict.json --min-approvals 0 --post` prints `✅ READY` and
sets success on both members; exit 0.

PR #182 refuses bad numbers in the policy file and lists `review_approval.min_approvals`
as a follow-up. That is a different setting (the REVIEW status of `forge post`); this
command's flag was not covered.

## Change

`commands/linked_merge.py` parses `--min-approvals` with a private argparse type,
`_min_approvals`: a whole number, at least 1. Anything else is an argparse error (one
line, exit 2) before the verdict is read or any host is called. Values of 1 and above
behave exactly as before; the default stays 1.

## Why here

The check lives in the command module only. The core `linked_merge.py` (`Rules`,
`evaluate`) is being changed by several open PRs, and the flag is the only way a user
sets `Rules.min_approvals` today, so refusing it at parse time closes the hole without
touching shared code.

## What can move

- `forge linked-merge` with `--min-approvals` of 0 or below: exits 2 with
  `argument --min-approvals: must be at least 1, got N` instead of judging the set and
  (with `--post`) setting statuses. A workflow that passes such a value starts failing;
  its members' statuses stay as they were, which is pending or failure unless set before.
- Nothing else. No score, dimension, gate threshold, Compliance tier, fingerprint,
  status text or spec changes; `forge score`, `forge post` and `forge approve` are
  untouched.

## Trade-offs and assumptions

- Assumes nobody intends "no approvals needed" for a linked set. Forge's linked-merge
  docs describe the status as waiting on approvals; a team that truly wants no review
  should not require the status rather than ask Forge to vouch for unreviewed PRs.
- `Rules(min_approvals=0)` built in code is still accepted; the dataclass is shared with
  open PRs and has no other caller.

## Follow-ups

- Validate `Rules.min_approvals` in `linked_merge.py` itself once the open PRs on that
  module land.
- `review_approval.min_approvals` in the policy (left as a follow-up by #182).
