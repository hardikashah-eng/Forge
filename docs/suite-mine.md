# Mining qualification cases from merged PRs

`forge agent qualify` judges an agent on a suite of cases ([agents.md](agents.md)).
`forge suite-mine` builds the **improvement** cases of such a suite from a repository's own
merged history, the way [Uber's SWE benchmark](https://www.uber.com/us/en/blog/uber-swe-benchmark/)
mines tasks from merged PRs: a PR is a case only if its own tests prove the change.

```sh
forge suite-mine ../flask --name flask --source https://github.com/pallets/flask \
  --reviewed reviewed.jsonl --limit 50 --sandbox-user forge-sandbox
forge suite verify   # once the suite is merged, it is locked
```

`--runs` and `--limit` must be at least 1 (exit 2 otherwise): a case is kept only on
results of tests that actually ran.

## Which PRs become cases

Newest first, each first-parent PR (merge or squash commit) is kept only if:

1. it changes **code and tests** together (docs-only and test-only PRs are skipped);
2. its test files, copied onto the tree **before** the PR, **fail**, and the same tests
   **pass** on the merged tree;
3. both results are the same on every run (`--runs`, default 2), so flaky, clock- and
   network-dependent tests drop out;
4. with `--reviewed`, the PR had at least one human review comment. The file is JSON lines,
   `{"pr": 123}` per line, exported from your platform. Mining itself never calls the network.
   A file that can't be read, or a row that isn't an object with a PR number (`123`, `"123"`
   or `"#123"`), stops the command with exit 2 and names the file and line.

Every skipped PR is printed with its reason.

## What a case holds

| Field | From |
|---|---|
| `base` | the commit before the PR: the agent starts there |
| `task` | the PR's commit message (title and body) |
| `hidden` + `check` | the PR's test files, run with `--test-command` (default `python -m pytest -q -p no:cacheprovider {tests}`) |
| `footprint` | the PR's non-test files: an improvement must stay inside them |
| `provenance` | the PR link (`--source`), the merge commit, label `mined` |
| `repo` | a git bundle of the repository, in `repos/` |

`forge agent qualify` checks each case out at its base with every later commit, ref, reflog
entry and remote removed, so the agent can't find the fix with `git log`, `reflog` or another
branch. A test pins that.

## Review before you lock it

- **Task text.** A commit message can name the solution ("use a dict instead of a list").
  Uber rewrites each description into behaviour only; until Forge does, edit the `task`
  of each case before merging the suite.
- **Names the hidden tests need.** If the tests import a new function, the task must name it.
- **Run it where running the code is safe.** Mining runs the repository's tests; use
  `--sandbox-user` as in the gate's test job.

## Not built yet

Regression cases (from reverted and regression-linked PRs in `forge outcomes`), other
languages' default test commands, and rewriting tasks into behaviour-only text.
