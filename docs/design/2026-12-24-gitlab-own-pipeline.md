# Linked merge: a GitLab member doesn't wait on Forge's own status

## Problem

`forge linked-merge` sets *Forge linked merge* on each member's head commit: pending while the set waits, failure when something needs fixing. On GitLab, a commit status set through the API joins the newest pipeline for that commit, and the pipeline's status is recomputed from every job and status in it. So once Forge has set pending, the member's head pipeline reads `running`; once it has set failure, it reads `failed`.

`GitLabProvider.fetch` read the head pipeline's overall status as one more check. On the next run it found the pipeline running (or failed) because of Forge itself, said "still running: pipeline" (or "failing: pipeline"), and set pending (or failure) again. The set never reached `ready`, whatever happened to the approvals and jobs. `--ignore-check` couldn't help: it never applied to the pipeline. The docs promise the opposite: "its own status and check runs are never counted, so the gate doesn't wait on itself".

The usual path hits it: the first run waits for an approval and sets pending; the approval arrives; every later run still waits on "pipeline".

## Change

`_pipeline_blocker` decides whether the head pipeline's overall status blocks:

| Head pipeline | Forge's own latest status on the head | Blocks |
|---|---|---|
| success, skipped, manual | any | no (as before) |
| running, pending, created… | pending | no: Forge's own pending status is enough to make it so |
| running, pending, created… | none, success or failure | yes, still running (as before) |
| failed | failure, and other statuses were read on the commit (or the pipeline is `external`) | no: Forge's own failure is enough to make it so |
| failed | anything else | yes, failing (as before) |
| canceled | any | yes, failing (as before) |

Every job is still read on its own from the commit's statuses, as before, so a job that is really running or failed still blocks, by name. Only Forge's own status as read today counts (with `--trusted-gitlab-author`, someone else's status of the same name excuses nothing).

## Trade-offs and assumptions

- Assumes GitLab's documented behaviour: an external status without `pipeline_id` or `ref` joins the newest pipeline for its commit, and that pipeline is the MR's head pipeline. If it instead goes to another pipeline, nothing changes: the head pipeline then doesn't read running or failed because of Forge.
- A failed pipeline with no jobs to read (a CI configuration error) still blocks even when Forge's own status is failure, so that case fails closed. A project with no CI at all gets an `external` pipeline holding only API statuses, and that one is excused.
- When Forge's own status is pending, a pipeline that is running only for a reason no job shows would no longer block. Every pipeline job is a commit status, so the jobs cover it.

## Tests

`tests/test_linked_merge_gitlab_own_pipeline.py` uses a fake GitLab client whose head pipeline folds in every status on the commit, as GitLab does. 6 of its 11 tests fail on `main` (own pending or failure read as the pipeline's; a waiting set never becomes ready; a failed set never recovers; an external pipeline; jobs still read one by one). The other 5 hold the unchanged cases: no Forge status yet, Forge's own success, a failed pipeline while Forge is pending, an untrusted status of the same name, a failed pipeline with no jobs.
