# GitLab: bot users don't count as approvers

## Problem

On GitLab, a REVIEW verdict turns into a **success** commit status once
`review_approval.min_approvals` people other than the author approve the merge request
(`forge post-gitlab`), and `forge linked-merge` counts the same approvers for a GitLab member
of a change set. Both use `gitlab.approvers`, which dropped a user only when the user object
had `bot: true` or the username ended in `-bot`.

GitLab's `/merge_requests/:iid/approvals` returns each approver with basic user fields only
(`id`, `username`, `name`, `state`, avatar and web URLs). It never includes a `bot` flag. And
the bots GitLab creates aren't named `*-bot`:

- project access tokens: `project_<id>_bot_<hex>` (older: `project_<id>_bot`, `project_<id>_bot<n>`)
- group access tokens: `group_<id>_bot_<hex>`
- service accounts: `service_account_<hex>`, `service_account_group_<id>_<hex>`

So an approval from an access token or service account (the usual way an agent or a CI job
talks to GitLab) counted as a person's, and a REVIEW verdict could go green with no person
approving. GitHub's path already drops `[bot]` logins, and Bitbucket's drops `app_user`.

## Change

`gitlab.is_bot(user)` (new, public) says whether a GitLab user is a bot: the `bot` flag where
an API gives it, a `-bot` suffix in any case (GitLab's own `alert-bot`, `GitLab-Admin-Bot`),
or a whole-name match on the access-token and service-account username patterns above.
`gitlab.approvers` uses it. Nothing else changes: no new API calls, the same statuses and
descriptions, and the author exclusion and head-SHA check stay as they were.

## What can move

- `forge post-gitlab` on a REVIEW verdict: an MR approved only by such bots now stays
  `pending` ("needs N more approval(s)") instead of `success`, and the success description
  lists only people.
- `forge linked-merge` with GitLab members: `approved_by` no longer lists those bots, so a
  set can wait for a person's approval where it was ready before.
- No score, dimension, scorecard field or Compliance tiering changes. GitHub and Bitbucket
  paths are untouched.

## Trade-offs

- The name is the signal. A service account an admin gave a custom username isn't caught.
  The alternative, looking up each approver with `GET /users/:id` (whose full entity has
  `bot`), costs a call per approver and fails differently when the token can't read users;
  left as a follow-up.
- A person whose username happens to match `project_<n>_bot`, `group_<n>_bot_<x>` or
  `service_account_<x>` would no longer count. The match is on the whole name, so
  `project_lead`, `project_42_botany` and `service_accountant` still count.
