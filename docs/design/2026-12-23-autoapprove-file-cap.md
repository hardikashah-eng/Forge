# Auto-approval: hold PRs whose file list GitHub cut short

## Problem

`autoapprove.for_pr` decides from GitHub's list of the PR's files: protected paths,
CODEOWNERS paths, risk-profile criticality and the changed-line limit all read that list.
GitHub's "list pull request files" endpoint returns at most 3,000 files. After that it
serves empty pages, with no error and no flag. `http.numbered_pages` stops at the first
empty page, so Forge saw the first 3,000 files as the whole PR.

A PR with 3,000 files that change no lines (new empty files, pure renames, mode changes)
plus one more file therefore hid that last file from every check. On `main`, with
`mode: approve`, a PR that adds 3,000 empty notes and edits `.github/workflows/gate.yml`
was approved: the workflow is protected by default, but Forge never saw it. The same
happens to a file past the limit with 900 changed lines: they never reach `max_lines`.

## Change

After `decide`, `for_pr` checks how many files GitHub listed. At 3,000 or more
(`GITHUB_LISTED_FILES`), the decision doesn't qualify and gets one more reason:
"GitHub lists only the first 3,000 changed files, so the rest can't be checked". Dry runs
record the hold the same way, so `agreement` grades it like any other hold.

`decide` is unchanged and stays pure: the limit is a fact about GitHub's API, not about
the PR, so it belongs next to the API call.

## Alternatives considered

- **Compare with the PR's `changed_files` count.** Exact, but one more API call, and every
  test that fakes `github.pr_files` would need to fake it too.
- **Read the file list from git.** The gate already has the trees, but `for_pr` gets only
  the trusted base checkout, and changing what it's given touches the post command.
- **Raise an error.** Approval problems never fail the gate (`for_pr`'s contract), so
  this is a hold, not an error.

## What can move

Only the auto-approval decision, for PRs where GitHub lists 3,000 or more files: they are
now held for a person, like any other hold. No scorecard dimension, score, gate,
fingerprint or locked spec changes.

## Trade-offs

- A PR with exactly 3,000 files is held even when GitHub's list is whole: the API can't
  tell the two apart. A 3,000-file PR needs a person anyway.
- The limit is GitHub's documented number, kept as a constant. If GitHub raises it, Forge
  holds more PRs than it needs to until the constant changes; it never approves more.
