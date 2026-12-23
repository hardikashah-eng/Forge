# GitHub call errors in `forge post` and `forge approve`

Status: **built** (bug fix). December 23, 2026.

Nothing here changes a locked spec, a score, a gate rule, how Compliance tiers findings or how approvals are evaluated.

## Problem

`forge post` (the gate workflow's last step) and `forge approve` (the approval workflow) call the GitHub API directly: `statuses`, `reviews`, `pr_author`, `pr_files` (auto-approval) and `set_status`. None of those calls caught an HTTP or network error. A 401, 404, 422, a rate limit or a dropped connection ended the run with a Python traceback and exit 1.

Exit 1 already failed the step, so the gate stayed closed, but:

- the log showed a traceback instead of which call failed and why;
- exit 1 is what `forge post` returns for a **failing verdict** (status `failure`/`error`), so a broken token looked like a blocked PR to anything reading the exit code;
- nothing promised the token stayed out of the message (urllib's messages don't include it today, but a proxy's reason text could).

## Fix

A new module, `src/forge/github_errors.py`, has one decorator, `guard_github_calls`, put on `_post` and `_approve` in `cli.py` (three added lines in `cli.py`, nothing else there changed).

When the command raises an `OSError` or `ValueError` (urllib's `HTTPError` and `URLError` are `OSError`s) **and the traceback passes through `forge/github.py`**, the guard prints one line and returns 2:

```text
forge: approve: GitHub call statuses failed: HTTP 403 rate limit exceeded (rate limited); status not changed
```

- The call is the first `forge.github` function in the traceback, the one `cli.py` (or a command module) called: `set_status`, `statuses`, `reviews`, `pr_author`, `pr_files`.
- An `HTTPError` shows its status code and reason; `(rate limited)` is added on 429, or on any status whose `X-RateLimit-Remaining` header is `0`. Other errors show their reason.
- Both token variables' values (`FORGE_GITHUB_TOKEN`, `GITHUB_TOKEN`) are replaced with `***`.
- Exit 2 is the code these commands already use when they can't run (no token). It's non-zero, so the gate step and the approval step still fail: **a GitHub error never becomes a pass.**

An error that didn't come from `forge/github.py` (a bad policy file, a full disk) still raises as before; the guard doesn't hide bugs elsewhere.

## What could change

| | Before | After |
|---|---|---|
| `forge post` / `forge approve` exit code on a GitHub error | 1 (uncaught exception) | 2 |
| Their stderr on a GitHub error | Python traceback | one line naming the call and status |
| Exit codes otherwise | unchanged | unchanged |
| Commit statuses, scores, gates, fingerprints, comments | unchanged | unchanged |

Anything that treated exit 1 from `forge post` as "the verdict failed" now sees 2 for "couldn't reach GitHub". Both workflows only check for non-zero.

## Tests

`tests/test_github_errors.py`, 8 tests. Five fail on `main` (each raises the HTTP or URL error): a refused `set_status` (401), a failed `reviews` read before any status is written (404), a rate-limited `statuses` read in `approve` (403 with `X-RateLimit-Remaining: 0`), a failed `pr_author` (422), and a network error whose reason contains the token. One passes on `main` too: an `OSError` from outside `forge/github.py` still raises. Two test the new module directly and can't run on `main`: `describe` and `failed_call`, and the decorator keeping the wrapped function's name and passing its result through.

## Trade-offs and limits

- **Traceback inspection names the call.** It needs no change to `github.py` (shared, and touched by several open PRs) and covers calls made from command modules too. The cost: a GitHub call made through a helper outside `github.py` that swallows the frame wouldn't be recognised and would still raise as before (fails loudly, not open).
- **No status is written on a read failure.** If `reviews` fails in `forge post`, the commit gets no new status. On a new commit that leaves the required check missing (PR blocked). On a re-run of the same commit an older status stays. Writing an `error` status first is a follow-up; it would need a second call to the API that just failed.
- **No retry.** A rate limit fails the run; re-running the job is the remedy.
- `post-gitlab` and `post-bitbucket` go through `platform_post.post` and aren't changed here.
