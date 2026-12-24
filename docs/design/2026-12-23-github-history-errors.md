# GitHub history commands: an HTTP error is one line, not a traceback

## Problem

`forge ci-history OWNER/REPO` and `forge review-history OWNER/REPO` read the GitHub API with
`github._request`, which lets `urllib.error.HTTPError` and `URLError` through. On `main`,
`commands/ci_history.py` catches nothing, so a bad or expired token (401), a misspelt or
private repository (404), or a rate limit (403/429) ends in a Python traceback and exit 1.
The traceback doesn't say which repository failed or what GitHub said (for example "Bad
credentials" or "API rate limit exceeded"), and exit 1 is the code Forge uses for "the gate
failed", not for "could not run".

## Change

Only `src/forge/commands/ci_history.py` changes; the fetchers in `forge.ci_history`,
`forge.review_history` and `forge.github_history` are untouched.

- An `HTTPError` while fetching prints one line and exits 2:
  `forge: GitHub answered HTTP <status> for <repo>: <reason>`. The reason is the status's
  reason phrase, followed by GitHub's JSON `message` in brackets when it says something
  different, folded to one line and cut at 300 characters.
- A `URLError` or timeout (no network, DNS failure) prints
  `forge: could not reach GitHub for <repo>: <reason>` and exits 2.
- The token is replaced with `***` if it appears anywhere in the line. Forge never puts it
  there itself; this guards against a server or proxy echoing it.
- Exit 2 matches what these commands already return for a missing token, and what
  `forge linked-merge` returns for a remote error.
- Nothing is written to `--out` when the fetch fails, as before: the error comes before
  `save`.

## What can move

No score, dimension, gate, label or report changes. Only runs that crashed on a GitHub error
change: they now exit 2 with one line on stderr instead of a traceback and exit 1. A script
that treated "exit 1" as "fetch failed" would now see 2.

## Not in this change

- `forge shadow-report` calls the same GitHub history helpers and has the same traceback on
  an HTTP error. Two open PRs edit `commands/shadow.py`, so it is left for a separate PR.
- A fetch that fails part-way (say, on the 300th PR's reviews) still keeps nothing; there is
  no resume. A 200 answer with an unexpected shape is not handled here either.
