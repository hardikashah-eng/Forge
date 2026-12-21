# Configurable creators for the REVIEW status `forge approve` trusts

Status: **built**. December 21, 2026. A small shared-file change (`github.py`, `policy.py`, `cli.py`) in a PR of its own, as [CONTRIBUTING.md](../../CONTRIBUTING.md) asks; it is the first follow-up listed in the GitHub App auth design (FRG-27, PR #57) and doesn't depend on that PR.

Nothing here changes a locked spec, a dimension, a score or a gate level. User docs: [../review-status-creators.md](../review-status-creators.md).

## Problem

`github.current_review_verdict` reads the newest **Forge compliance gate** status on a commit and returns the verdict it names only if the status is a REVIEW whose creator is exactly `github-actions[bot]`. `forge approve` acts only on that verdict.

FRG-27 lets the gate post with a GitHub App's installation token. Statuses posted that way have the App's bot login as creator, so `forge approve` ignores them: a REVIEW verdict posted by the App can never be turned green by an approval. Until this is fixed, a repo with `review_approval.required: true` can't move its report job to an App.

## The backlog item and the goal it serves

| | |
|---|---|
| Item | Follow-up 1 of FRG-27 "Keyless GitHub App auth for the gate" (P2, proposed); unblocks PR #57's App switch with `review_approval.required: true` |
| Verification | Unit tests: default unchanged; a configured App login is trusted; anything else still isn't; `forge approve` end to end with a policy file |
| Validation | A repo running the report job as an App gets a REVIEW turned green by an approval (to run once #57 lands) |
| Goal | The trust-model row "Agents can't edit the gate to approve themselves": with both jobs on an App, a status from another workflow (`github-actions[bot]`) stops counting |

This touches only the human-approval path for REVIEW. It doesn't make any score other than Compliance and Security gate a merge, in line with the December 20 proof replay and the draft policy.

## Goals and non-goals

Goals:

- Name the accepted creator login(s) in the trusted policy: `gate.review_approval.status_creators`.
- Default unchanged: only `github-actions[bot]`.
- The list never comes from the PR.
- Reject entries that would widen trust by accident (empty list, wildcards, non-logins) when the policy loads.

Non-goals:

- Switching the gate's workflows to an App (PR #57 and the repo owner's call).
- GitLab and Bitbucket: their approval paths don't read a status creator.
- Verifying an App by its numeric id rather than its login (see Alternatives).

## Design

```mermaid
flowchart LR
  P[".forge/policy.yaml<br/>(default branch checkout)"] -->|status_creators| A["forge approve"]
  S["commit statuses<br/>(GitHub API, newest first)"] --> V["current_review_verdict(entries, creators)"]
  A --> V
  V -->|"newest gate status is REVIEW<br/>and creator in list"| R["check approvals<br/>against that verdict"]
  V -->|otherwise| N["nothing to do"]
  R --> W["set status<br/>(pending or success)"]
```

- `policy.ApprovalPolicy.status_creators: list[str]`, default `["github-actions[bot]"]`, `min_length=1`, each entry matching a GitHub login (`[A-Za-z0-9][A-Za-z0-9-]{0,38}`, optionally `[bot]`).
- `github.current_review_verdict(entries, creators=DEFAULT_STATUS_CREATORS)`: the old one-argument call keeps its exact behaviour. Logins compare case-insensitively (GitHub logins are unique without regard to case).
- `cli._approve` reads the list from the same `--policy` file it already reads for approvals and passes it in.
- `github.py` doesn't import `policy.py` (no new import edge); the default lives in both modules and a test checks they agree.

## Alternatives considered

| Option | Why not (for now) |
|---|---|
| A CLI option or env var (`--status-creator`, `FORGE_STATUS_CREATOR`) | Both are set by the workflow on the default branch, so they're also trusted, but they put a trust decision in YAML that isn't the policy. One place (the policy, code-owned under `.forge/`) is easier to review. Easy to add later. |
| Trust any `[bot]` creator | Any App installed with `statuses: write` could then post a REVIEW that names a verdict. |
| Match the App by numeric id (`creator.id`) | Survives an App rename, but ids are opaque to reviewers of the policy. Logins are what GitHub shows. A follow-up could accept `id:<n>` entries. |
| Read the creator from the status's `target_url` or description | Both are written by whoever posts the status, so anyone could forge them. |
| Skip the creator check when the context matches | Any workflow could post a status named **Forge compliance gate**. |

## Testing

`tests/test_review_status_creators.py`:

- default policy is `["github-actions[bot]"]` and an App status is ignored without configuration;
- policy and `github` defaults are equal;
- a configured App login is trusted (any case); a newer status from someone else, another App, or a non-REVIEW status still returns None;
- an App-only list stops trusting `github-actions[bot]`;
- a status with no creator is never trusted;
- the policy rejects `[]`, `*`, `*[bot]`, `""`, spaces, URLs and over-long logins;
- `cli._approve` end to end with stubbed GitHub calls: no policy, App status → nothing posted; policy naming the App → a pending REVIEW status naming the App's verdict.

Existing `tests/test_gate_integrity.py` still passes unchanged (the default path).

## Risks and threat model

- **Widening trust.** Each listed login can post a REVIEW status naming any verdict, and approvals are then checked against that verdict. Listing a person or a shared bot would let them choose which verdict needs approving (still not bypassing the approval itself, but e.g. turning a BLOCK commit into REVIEW). Mitigations: the policy file is on the default branch and code-owned; the validator rejects wildcards and empty lists; the user docs say what not to list.
- **Lock-out by misconfiguration.** Listing only the App while `forge-approval.yml` still posts as Actions means the first approval run's own status hides the verdict from the next run. The user docs give a table of what to list for each combination. Failure mode is safe: the status stays pending; nothing turns green.
- **YAML flow lists.** `[github-actions[bot]]` doesn't parse; the policy fails to load (fail closed, loud). Docs say to quote.
- **Policy from the PR.** `forge approve` has no PR checkout; its `--policy` is the default branch's. Unchanged by this PR.

## Trade-offs and assumptions

- **Default unchanged** (`github-actions[bot]` only), so merging this changes nothing for any repo until its policy says so. Safer and reversible.
- **Policy only, no CLI/env override**: one reviewable source of truth; costs a policy edit to switch, which is the right friction for a trust change.
- **Case-insensitive compare**: assumes GitHub's guarantee that logins are unique without regard to case.
- **Non-empty list enforced**: an empty list would silently disable approvals; rejecting it at load is louder. Someone who wants no approvals at all sets `required: false`.
- **Login, not App id**: readable, but an App rename needs a policy edit (until then the status stays pending: safe).
- **Default duplicated** in `github.py` and `policy.py` rather than a new import edge; a test keeps them equal.
- Adding the key to a policy changes the policy hash in later verdict fingerprints, as any policy edit does.

## Follow-ups

1. Once #57 lands, switch `forge-approval.yml` and the report job to the App together, and set `status_creators` to the App's login alone.
2. Optionally accept `id:<number>` entries to pin an App by id.
3. `forge policy check` (or the doctor command, if added) could warn when `status_creators` names a non-bot login.
