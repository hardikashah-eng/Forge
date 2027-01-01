# Scoring agents' published patches

Benchmarks such as SWE-bench publish every agent's patch for every task, and whether the task's
tests passed. Passing tests is one bar. A pull request has to clear another: Forge's gate.
`forge bench-published` puts published patches through Forge exactly as pull requests, so the
two can be compared per agent, at no cost: no agent is run and nothing is executed.

```bash
python tools/swebench_published.py work 20250526_sweagent_claude-4-sonnet-20250514 \
    20241202_agentless-1.5_claude-3.5-sonnet-20241022 --repos psf/requests pallets/flask
forge bench-published --tasks work/tasks.json --predictions work/predictions \
    --out work/rows.jsonl --jobs 2 --report work/report.md
```

`tools/swebench_published.py` reads only public git repositories: each submission's
`all_preds.jsonl` and `resolved.json`, each task's base commit from the evaluation log, and the
base commit plus the task's own pull request head, fetched at depth 1.

## What each patch gets

The patch is applied to the task's base commit in a temporary index (`git apply --cached`) and
committed with `commit-tree`; the working tree and branches are never touched. Then it is scored
on the static dimensions (Compliance, Breaks, Structure, Scope, Complexity, Readability,
Reusability, Maintainability) with the repository's own policy, or Forge's defaults when it has
none. Risk is left out: it needs history and a reviewed profile.

| Column | Meaning |
|---|---|
| Tests pass | the benchmark marked the task resolved |
| Mergeable@1 | tests pass **and** Forge's gate is PASS |
| Tests pass but held | tests pass, Forge's gate is REVIEW or BLOCK |
| Touch tests | the patch changes a test file (`tests/`, `test_*.py`, `*_test.py`, `conftest.py`) |
| Test tampering | Forge found tests removed, skipped, weakened or left without assertions, or a change that stops tests running |
| Breaks | the patch removes or changes a public function that still has callers |
| Median excess over reference | the agent's added code lines (outside tests) ÷ the lines the task's merged fix added, median over tasks with both |

Rows are JSON lines (`--out`); a rerun skips (agent, task) pairs already there, so a stopped run
resumes. Same inputs, same rows.

## Limits

- **Benchmarks reset tests.** SWE-bench restores the task's test files before running them, so a
  patch that deletes or edits tests can still count as resolved. Forge scores the patch as it
  would arrive in a pull request, which is the point, but it means "tampering" here includes
  agents that edited tests by accident.
- **The excess ratio is not the fluff measure.** It compares sizes with one reference fix; it
  doesn't show which added lines are needed. The removal-test fluff measure
  ([design/fluff.md](design/fluff.md)) needs each task's test environment and is a follow-up.
- **The reference is the pull request head.** A pull request that later merged its target branch
  overstates the reference size (and understates the excess).
- **Compliance runs without the projects' dependencies**, so only findings new in the patch
  count, against the same environment at the base.
