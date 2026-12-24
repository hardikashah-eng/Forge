# Say why there is no merge base, and what to do

Status: **built** (bug fix). December 22, 2026.

Nothing here changes a locked spec, a score, a gate or a fingerprint. Only the text of an error that already stopped the run changes.

## Problem

`git merge-base A B` exits 1 and prints nothing when the two commits share no history it can see. Two common cases:

- A shallow clone whose history stops before the fork point. The default `actions/checkout` fetches a single commit, so this is the first thing many CI users hit.
- Unrelated branches (an orphan branch, or two repos' histories).

`gitutil._git` built the error from git's stderr, so Forge printed `forge: git merge-base <sha> <sha>: ` with an empty reason and exited 2. `forge score`, `forge check`, `forge explain` and the MCP tools that start from the merge base (`check_compliance`, `check_tests`, `score_pr`, `provenance_report` and others through `context.load`) all showed the same blank message, with no hint to fetch more history or pass `--no-merge-base`.

Reproduced on `main` (25101e9): clone a two-branch repo with `git clone --depth=1 --no-single-branch`, then `forge score --base origin/main --head origin/feat` prints `forge: git merge-base d97341… d4f3c3…: ` and exits 2.

## Fix

`gitutil.merge_base` runs git itself so it can see the exit code. On exit 1 with empty stderr it fills in the reason:

- Shallow repository (`git rev-parse --is-shallow-repository` is `true`): the clone's history doesn't reach the fork point; fetch more (`git fetch --unshallow`, or `fetch-depth: 0` in `actions/checkout`) or pass `--no-merge-base`.
- Otherwise: the two commits share no history; pass `--no-merge-base`.

Every other failure (a bad revision, exit 128) keeps git's own stderr, as before. The message keeps its `git merge-base <base> <head>: ` prefix, so anything matching on it still matches. A found merge base is returned unchanged.

## Tests

`tests/test_merge_base_hint.py` (new): a shallow clone, unrelated histories, a bad revision, a normal fork point, and `forge score` end to end (exit 2 and the hint on stderr). The shallow, unrelated and CLI tests fail on `main`.

## Trade-offs and assumptions

- Assumes exit 1 with no stderr means "no common ancestor", which is what git documents for `merge-base`. Any other exit 1 with text keeps git's text.
- The hint names `--no-merge-base`, a CLI flag. MCP callers that hit it have no such parameter; the fetch advice still applies to them.
- One extra `git rev-parse` runs only on the failure path.
- `_git` is left as it is, so its other callers and the nearby lines in open PRs are untouched.
