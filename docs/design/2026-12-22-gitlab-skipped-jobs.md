# Linked merge: a skipped GitLab job isn't still running

## Problem

`forge linked-merge` reads each GitLab member's commit statuses
(`/repository/commits/<sha>/statuses`), keeps the newest entry per job name and sorts
each into failing or still running. The mapping from GitLab's job states had no entry
for `skipped`, so a skipped job fell through to the default, `pending`, and was listed
as *still running*.

GitLab skips jobs every day in a pipeline that passed: a `when: on_failure` job
(a failure notification, a cleanup) is skipped whenever nothing failed, and such jobs
don't allow failure by default, so the `allow_failure` filter didn't drop them. The
member then carried the soft blocker "still running: notify-on-failure" for good, the
set stayed `waiting`, and every member's *Forge linked merge* status stayed pending
although every check had passed. The head-pipeline check right below already treated
a `skipped` pipeline as finished; only the per-job entries disagreed, and so did the
GitHub provider, which treats a `skipped` check run as done.

## Fix

A job whose newest entry is `skipped` is left out of both lists: it never ran, so it
is neither evidence of a failure nor something to wait for. Only the newest entry per
name decides, as before, so a job skipped on one pipeline and re-run and failed on a
later one is still failing.

## What can move

- `forge linked-merge` on a set with a GitLab member: the outcome can move from
  `waiting` (status `pending`) to `ready` or `merging` (status `success`) when the only
  thing it waited on was a skipped job. The comment's *Blocking* cell loses the
  "still running: <job>" entry.
- Nothing else: GitHub members, the change-set verdict, scorecards, `forge post-gitlab`
  and every dimension score are unchanged.

## Trade-offs and assumptions

- A skipped job is taken to mean "didn't need to run". When an earlier job failed and
  later jobs were skipped because of it, the failure is still listed from the failed
  job itself and from the head pipeline, so the set still waits.
- `manual` jobs are left as they are (still running): a blocking manual job waits on a
  person, which is what the soft blocker says. A manual job that allows failure was
  already dropped by the `allow_failure` filter.
