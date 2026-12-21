# Linked PRs merge together or not at all

Status: **built** (backlog FRG-13, P1, roadmap step 9 "Cross-repo enforcement and dashboard"; March slice "Cross-repo, dashboard, 0.2"). December 21, 2026.

Nothing here changes a locked spec. [`spec/changeset/changeset.v1.md`](../../spec/changeset/changeset.v1.md) already says the set "merges together or not at all"; this is the enforcement it promised. No score, gate threshold or fingerprint of a scorecard or change set changes.

User docs: [../linked-merge.md](../linked-merge.md).

## Problem

PR #13 made Forge score linked PRs across repos as one change set and show every member the **change-set** gate, so no member *passes* on its own while another blocks. But a pass is all it was: once every member had a green Forge status, nothing stopped someone merging one member and leaving the rest. Each repo's branch protection only sees its own PR. Three gaps:

1. **Readiness of the others.** Member A could merge while member B was still unapproved, red, conflicting or behind. The set's verdict is about the code, not about whether the other PRs can actually land.
2. **Staleness.** The verdict was computed for particular head commits. A push to B after scoring left A's success status standing.
3. **Partial merges after the fact.** When one member did merge alone, nothing said so on the others, and the set looked as healthy as before.

## The backlog item and the goal it serves

| | |
|---|---|
| Item | FRG-13 "Linked PRs merge together or not at all" (P1, ~3 days) |
| Builds on | #13 "Cross-repo change sets: score linked PRs together, gate as one" |
| Goal | Roadmap step 9's exit criterion "Linked PRs merge together or not at all" ([roadmap.md](../roadmap.md)); the trust-model row "Splitting a risky change into small PRs" |

## Goals and non-goals

Goals:

- A **required status per member** that is success only while every member is approved, green and mergeable at the head commits the verdict scored.
- A **set fingerprint** over (host, repo, PR, head SHA) so a push to any member resets every member.
- A **clear message** naming the member that blocks and why, and a **merge-order hint**.
- **Detection** when a member merged alone, flagged as a broken set on every member.
- **Deterministic and offline-testable**: a pure decision function over the hosts' state; hosts injected; no live calls in tests; no new dependencies; idempotent re-runs.
- GitHub and GitLab members in one set.

Non-goals:

- **Merging.** Forge never merges, never auto-merges, never reverts. A status check is all it controls.
- Atomic cross-repo merges (no host offers them; see alternatives).
- Re-scoring. `forge linked-merge` reads the verdict `forge changeset --json` wrote; it never computes or changes scores.
- Bitbucket members, a merge queue, a dashboard (follow-ups).

## Design

```mermaid
flowchart LR
    EV["Any member event<br/>push, review, check, merge, close"] --> RUN["Trusted gate job"]
    RUN --> CS["forge changeset --json<br/>verdict at scored heads"]
    CS --> LM["forge linked-merge --post"]
    LM --> GH["GitHub provider<br/>PR, reviews, statuses, check runs"]
    LM --> GL["GitLab provider<br/>MR, approvals, statuses, pipeline"]
    GH --> EVAL["evaluate()<br/>pure: verdict + member states"]
    GL --> EVAL
    EVAL --> D{"Outcome"}
    D -->|ready / merging| OK["success on every open member<br/>Forge set fp: merge order"]
    D -->|waiting / re-score| HOLD["pending or failure on every open member<br/>names the blocking member"]
    D -->|block / broken| NO["failure on every open member<br/>broken set said on all, merged too"]
    OK --> HUMAN["People merge, in order,<br/>while every status is green"]

    classDef new fill:#f6b26b,stroke:#b45f06,color:#000
    class LM,GH,GL,EVAL,D,OK,HOLD,NO new
```

### Pieces

- `src/forge/linked_merge.py`: the `Ref`/`MemberState` model, `merge_order`, `fingerprint`, the pure `evaluate`, the comment Markdown, and two providers (`GitHubProvider`, `GitLabProvider`) behind a small `Provider` protocol (`fetch`, `set_status`, `upsert_comment`). Providers take their HTTP function by injection, so tests pass fakes.
- `src/forge/commands/linked_merge.py`: the `forge linked-merge` command, discovered like every command module; `cli.py` is untouched.
- `src/forge/changeset.py`: three optional manifest fields on `Member`: `gitlab_project` and `mr` (a GitLab member), and `merge_after` (order hint). They aren't in the change-set fingerprint, so existing verdicts are unchanged.

### The decision

`evaluate(changeset, states, rules)` looks at the members in merge order and takes the first outcome that applies:

1. **broken**: a member closed without merging; or a member merged whose own trusted *Forge linked merge* status on its head isn't `success` for the **current** set fingerprint (it merged alone, or another member changed after it merged).
2. **complete**: every member merged with the set.
3. **stale**: a member's head isn't the commit the verdict scored → pending everywhere, "re-score the set".
4. **blocked**: the change-set verdict is BLOCK → failure everywhere.
5. **waiting**: any open member isn't ready. Hard reasons (red check, conflicts, changes requested) make it failure; soft ones (draft, approvals missing, checks running, mergeability unknown, behind) pending.
6. **merging** (some merged with the set, the rest ready) or **ready** → success everywhere, with the merge order or the next member.

Every open member gets the **same** state and description, so one member can't be green while another is held. Merged and closed members get no status (their commits are done), only the comment.

### The set fingerprint and why no state is stored

`sha256(link, sorted[(host:repo#PR, head SHA)])`. Status descriptions start `Forge set <fp[:12]>:`, so the fingerprint survives the hosts' description limits. To tell "merged as part of a ready set" from "merged alone", Forge reads back its own latest status on the merged member's head commit: if it was `success` for the current fingerprint, the merge happened while the whole set was ready at these exact heads. The hosts hold that history, so the command keeps no database and any run anywhere reaches the same answer. On GitHub only statuses from trusted creators count (default `github-actions[bot]`), so a status forged with the same name and text by someone else is ignored.

### Readiness, per host

| | GitHub | GitLab |
|---|---|---|
| Merged / closed | `merged` / `state` | `state` |
| Approved at head | each person's latest review is `APPROVED` with `commit_id` = head; author and bots excluded | `approved_by` minus author and bots (relies on *remove approvals when commits are added*) |
| Changes requested | latest review `CHANGES_REQUESTED` | not read |
| Checks | latest status per context + latest check run per name, ours and `--ignore-check` excluded | latest commit status per name (allowed failures skipped) + head pipeline |
| Mergeable | `mergeable` and `mergeable_state` ≠ `dirty`; `null`/`unknown` → not computed; `blocked` ignored (our own required status causes it) | `has_conflicts`, `detailed_merge_status` |
| Behind | `mergeable_state: behind` | `detailed_merge_status: need_rebase` |

### Idempotency

The decision is a function of what was read. `apply` compares each member's current trusted Forge status (state and description) with the decided one and writes only on a difference; the comment is rewritten only when its text changes. A second run on unchanged hosts writes nothing.

## Alternatives considered

| Alternative | Why not |
|---|---|
| Have Forge merge the whole set (a bot with merge rights) | Forge must never merge: it would hold write power over every repo and become the target. Cross-repo merges still can't be atomic. |
| Store set state in a database or a gate-repo file | Another trust root to protect and keep consistent. The hosts' commit statuses already record what Forge said, per commit. |
| Rely on the existing Forge compliance gate (#13 shows every member the set's gate) | That status is about the code's verdict; it stays green while another member is unapproved, red or behind, and after a push elsewhere. |
| Per-member status that only says "the others are ready" | Asymmetric: the last member to become ready could merge first. Giving every member the same state is simpler and symmetric. |
| GitHub merge queue across repos | Merge queues are per repo. They do close the push-then-merge window inside a repo, so they're a complement (follow-up), not a replacement. |

## Testing

`tests/test_linked_merge.py`, all offline (fake GitHub and GitLab APIs behind the injected request functions):

- all-ready set → success on every member, description carries the set fingerprint and merge order;
- one member red, unapproved, behind, conflicting, mergeability unknown, running, changes requested or draft → every member held, message names that member and reason;
- a push to one member → new fingerprint, both reset to pending ("re-score");
- verdict BLOCK → failure everywhere;
- member merged alone → broken, said on every member including the merged one; merged in order after a ready run → "merging", then "complete"; merged then another member pushed → broken;
- closed member → broken;
- a forged *Forge linked merge* status from an untrusted creator doesn't count;
- merge order from `merge_after`, unknown names and cycles rejected;
- review rules (latest per person, at head, author and bots excluded);
- GitHub mergeability mapping (`blocked` ignored);
- a set across GitHub and GitLab, pending while the GitLab pipeline runs, then ready, then merging after the GitLab member merges first;
- re-runs write nothing (both hosts); missing token → exit 2; JSON output.

## Risks

- **Race window.** Between a push and the next run, other members still show success. Detected afterwards as broken, not prevented. Mitigation: trigger on every member's events; merge queues.
- **Trust of the status.** If someone can set statuses as the trusted creator, they can fake readiness. Same trust model as the Forge compliance gate: the token lives only in the trusted gate job; require the status from that source in branch protection.
- **Rebases after a partial merge** break the set even when nothing changed in substance. Conservative by design; people decide.
- **GitLab approvals** carry no commit; correctness depends on the project's *remove approvals on push* setting.
- **API cost.** About four GitHub calls per member per run; fine for sets of a few PRs and event-driven runs.

## Follow-ups

- Bitbucket members (`post-bitbucket` has the status and comment calls already).
- A reference trusted workflow for the gate repo, with `repository_dispatch` relays in member repos (a separate PR: it touches gate workflows and needs a `Forge-Test-Change:` trailer).
- MCP tool `linked_merge_status` and an `agents` skill step (separate PR, to stay clear of the MCP table in open work).
- Merge-queue integration on GitHub to close the window inside each repo.
- Show set state on the governance dashboard (rest of step 9).
- Optional: a per-member GitLab API root for sets that span gitlab.com and self-managed.
