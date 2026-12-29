# Linked merge: linked PRs merge together or not at all

`forge changeset` scores PRs in several repos that make up one change and gates them as one ([scoring.md §11](scoring.md#11-multi-repo-change-sets), [`spec/changeset/changeset.v1.md`](../spec/changeset/changeset.v1.md)). That decides **whether** the set may merge. `forge linked-merge` decides **when**: every member's **Forge linked merge** status stays pending (or failed) until every member is approved, green and mergeable at the head commits the change-set verdict scored.

Forge never merges anything. It reads each PR, decides, and sets one commit status and one comment per PR. People (or a merge queue) still press merge; the required status makes sure they can only do it while the whole set is ready.

Design record: [design/2026-12-21-linked-merge.md](design/2026-12-21-linked-merge.md).

```sh
forge changeset changeset.yaml --json > changeset.json   # score the set (checkouts needed)
forge linked-merge changeset.json                          # dry run: print the decision
forge linked-merge changeset.json --post --target-url "$RUN_URL"   # set statuses, keep comments
```

## The manifest

The same manifest `forge changeset` reads. Each member names its PR on GitHub (`repository`, `pr`) or its merge request on GitLab (`gitlab_project`, `mr`), and may say which members merge before it:

```yaml
link: JIRA-142
members:
  - name: schema
    repo: ../schema
    base: origin/main
    head: origin/feat/jira-142
    gitlab_project: platform/schema
    mr: 31
  - name: api
    repo: ../api
    base: origin/main
    head: origin/feat/jira-142
    repository: acme/api
    pr: 812
    merge_after: [schema]     # merge order hint: schema first
  - name: web
    repo: ../web
    base: origin/main
    head: origin/feat/jira-142
    repository: acme/web
    pr: 455
    merge_after: [api]
```

`merge_after` only orders the hint; members without it keep manifest order. A name that isn't in the set, or a cycle, is an error.

## What each member's status says

Every status description starts `Forge set <fingerprint>:`. The set fingerprint is a hash of the link and every member's (host, repository, PR, head SHA), so **a push to any member changes it and resets every member**.

| Outcome | Status on every open member | When |
|---|---|---|
| ✅ ready | success: `ready: merge in order schema → api → web` | every member open, not a draft, approved by `--min-approvals` people other than its author at its head, every other check and status green, mergeable, not behind, at the commit the verdict scored; verdict not BLOCK |
| 🔀 merging | success: `merging: schema merged; merge api next` | some members merged while the set was ready (their own status said `success` for this same fingerprint), the rest still ready |
| ⏳ waiting | pending, or failure if something needs fixing: `waiting on web (acme/web#455): failing: test (+1 more)` | any member isn't ready. Pending: draft, approvals missing, checks running, mergeability not computed, behind. Failure: a red check, merge conflicts, changes requested |
| 🔁 re-score | pending: `re-score the set: api (acme/api#812) moved to 1a2b3c4 after the verdict scored 9f8e7d6` | a member's head isn't the commit the verdict scored. Run `forge changeset` again |
| ⛔ block | failure | the change-set verdict is BLOCK |
| 💥 broken | failure: `set broken: api (acme/api#812) merged alone at 1a2b3c4, before the whole set was ready` | a member merged without a ready status for the current set, merged and then another member changed, or a member was closed without merging |
| ✅ complete | (nothing to set) | every member merged together |

The comment (kept up to date on every member, merged ones included) shows the whole set: each member's PR, head, scored head, state and what blocks it, then the set and verdict fingerprints. Forge finds its own comment by the marker it writes as the first line; a reply that quotes or pastes the comment is someone else's and is never edited.

The status names the **first** blocking member in merge order and counts the rest. Its own status and check runs are never counted, so the gate doesn't wait on itself; name any other check that shouldn't count, such as the job that runs `forge linked-merge`, with `--ignore-check` (repeatable).

### How "merged alone" is detected, without storing anything

When the set is ready, Forge sets `success` with the set fingerprint on every member's head commit. A merged member is accepted only if Forge's own latest status on its head is `success` **for the current fingerprint**. On GitHub only statuses whose creator is trusted count (`--trusted-creator`, default `github-actions[bot]`), so someone else's status with the same name and text doesn't. On GitLab, `--trusted-gitlab-author` does the same (default: any author; see limits).

## Running it

The statuses are the gate: on each member's target branch, require **Forge linked merge** as a status check (on GitHub, restrict it to the app or bot that sets it; on GitLab, as an external status check or with *pipelines must succeed*). Also turn on *dismiss stale approvals* (GitHub) or *remove all approvals when commits are added* (GitLab).

Run the command from **one trusted place** (a gate repository's workflow on the default branch, or a protected GitLab project), never from a member PR's own branch, for every event that can change readiness:

- a PR opened, pushed (`synchronize`), closed or merged, in **any** member repo;
- a review submitted or dismissed;
- a check suite or status completed.

A small workflow in each member repo can forward those events with `repository_dispatch`, and a schedule (every few minutes) catches anything missed. Each run re-scores the set first (`forge changeset`, which needs checkouts of every member at base and head) and then runs `forge linked-merge --post`. Runs are idempotent: a status or comment that already says the same thing isn't written again.

The token needs, on every member repo: read access to pull requests, reviews, statuses and checks, and write access to commit statuses and PR comments. A workflow's `GITHUB_TOKEN` can't write to other repos, so use a GitHub App token or a fine-grained token, and pass the login that sets the statuses as `--trusted-creator` (for an app, `<app-slug>[bot]`).

| Option | Default | |
|---|---|---|
| `--post` | off | set the statuses and keep the comments; without it, print the decision and exit 1 unless the set may merge |
| `--no-comment` | off | with `--post`: statuses only |
| `--min-approvals N` | 1 | approvals each member needs at its head commit; at least 1 (0 or below is refused, exit 2) |
| `--json` | off | print the decision as JSON |
| `--target-url URL` | none | the link on every status |
| `--trusted-creator LOGIN` | `github-actions[bot]` | GitHub logins whose *Forge linked merge* statuses count; repeatable |
| `--trusted-gitlab-author NAME` | any | GitLab users whose statuses count; repeatable |
| `--ignore-check NAME` | none | a check or status that doesn't count; repeatable |

Tokens: `FORGE_GITHUB_TOKEN` or `GITHUB_TOKEN` for GitHub members; `GITLAB_TOKEN` and `GITLAB_API_URL` (or `CI_API_V4_URL`) for GitLab members, as for [`forge post-gitlab`](gitlab.md). Exit status: 0 once statuses are set with `--post`; 2 when a token is missing, the verdict can't be read or a host can't be reached.

## Limits

- **There is a window.** Between a push to one member and the next run, the other members still show `success` and could be merged. Forge catches that afterwards (the set is flagged broken on every member) but can't prevent it. Keep the window small by triggering on every member's events; a merge queue that re-checks required statuses closes it.
- Forge can't undo a merge. A broken set needs a person: merge the rest quickly, or revert.
- After a partial merge, a push to a remaining member (even a rebase) breaks the set, because the merged part was approved together with the old commit. Re-score and re-review.
- Bitbucket members aren't supported yet. All GitLab members use one API root.
- GitLab approvals carry no commit, so "approved at the head" relies on *remove all approvals when commits are added*. GitLab's *changes requested* isn't read.
- On GitHub, `mergeable_state: blocked` is ignored, because the gate's own required status causes it; approvals and checks are judged directly instead.
