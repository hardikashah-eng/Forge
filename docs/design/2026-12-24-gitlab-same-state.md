# GitLab: re-posting a pending status is not an error

## Problem

GitLab's commit-status API (`POST /projects/:id/statuses/:sha`) keeps one *active* status per name while it is pending or running. Posting `pending` again under the same name tries the state machine's `enqueue` transition from `pending`, which GitLab refuses with HTTP 400:

```text
{"message": "Cannot transition status via :enqueue from :pending (Reason(s): ...)"}
```

A finished status (`success`, `failed`) isn't refused: GitLab starts a new status instead.

Forge re-posts on every run:

- `forge post-gitlab` sets **Forge compliance gate** every time. A REVIEW verdict waiting for approvals is `pending`, so retrying the job (or re-running it on an approval event while approvals are still missing) got the 400. On `main` the `HTTPError` isn't caught: the command ends with a traceback.
- `forge linked-merge --post` re-posts **Forge linked merge** when the state *or the description* changed. A member that stays pending for a new reason (pipeline done, mergeability still being computed) got the 400, the command exited 2, and the members after it in the merge order weren't updated.

The GitLab behaviour comes from GitLab's own API code (`lib/api/commit_statuses.rb` rescues `StateMachines::InvalidTransition` as a 400), not from this repo's docs; the tests emulate that rule.

## Change

`gitlab.Client.set_status` treats exactly that refusal as done: an HTTP 400 whose message says `Cannot transition status via :<event> from :<state>` where `<state>` is the state Forge sent. Anything else (another state, another 400, a non-JSON body, 403, 500) is raised as before. It also takes the status `name` (default **Forge compliance gate**), and `linked_merge.GitLabProvider.set_status` now calls it with **Forge linked merge** instead of building its own request, so both commands share the one rule.

## Trade-offs

- GitLab keeps the earlier description on a refused pending status. The status is still pending, which is what gates the merge; only its text can lag (for example "needs 2 more approval(s)" after one person approved). Updating it would mean moving the status through another state (`running`), which shows as a running job in GitLab, so it isn't done.
- `forge linked-merge` still lists the refused status as changed, because `apply` can't tell. On the next run its own status still shows the old description, so it posts again and is refused again; harmless, but not silent.
- The match is on GitLab's message text. If GitLab rewords it, Forge is back to failing loudly, never to passing a status it didn't set.
- `linked_merge._GITLAB_STATES` is left in place (now unused) so this change doesn't touch lines other open PRs edit.
