# Change-set member names must be unique

## Problem

A change set keys each member by its `name`: the per-member scores on every aggregated
dimension (`member_scores`), the criticality bonus that Risk's `max_plus_critical` adds,
the reasons under the table, and the linked-merge state of each PR. The manifest didn't
check that names are unique, so a manifest that named two members `svc` was scored
without complaint:

- the comparison table showed the second member's score in both `svc` columns
  (Reusability showed 80 and 80 under a change-set score of 89; the first member had
  scored 100);
- Risk's `max_plus_critical` bonus used the second member's highest criticality for the
  first member too, so the set's Risk score could be off by the 5-point bonus;
- reasons read `Compliance: svc: block` twice with no way to tell which PR;
- `forge linked-merge` later failed with "the PR states don't match the change set's
  members" or an empty "merge_after has a cycle among:".

## Change

`changeset.Manifest` gets an after-validator that refuses repeated member names and lists
each repeated name. It runs wherever a manifest is built: `forge changeset` (via
`load_manifest`), the `score_change_set` MCP tool (`Manifest.model_validate`) and tests.
Nothing is scored for a refused manifest.

## Trade-offs and assumptions

- Refusing is chosen over renaming (`svc`, `svc-2`): names are what `merge_after` refers
  to, so guessing which `svc` a dependency meant would be wrong half the time.
- The error is a pydantic `ValidationError`, the same as any other malformed manifest
  (a missing `link`, a member without `repo`); how the CLI prints it is unchanged.
- Names are compared exactly; `API` and `api` are still two members.

## Not changed

Scores, gates and fingerprints of every manifest with distinct names. `linked_merge.py`,
`cli.py` and the locked aggregation spec are untouched.
