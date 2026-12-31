# Passing the tests isn't passing review: 10 SWE-bench Lite agents through Forge

*December 31, 2026. Data: [rows](data/2026-12-31-swebench-lite-published.jsonl), [tasks](data/2026-12-31-swebench-lite-tasks.json). Method: [published-patches.md](../published-patches.md).*

Ten agents' published SWE-bench Lite patches were scored by Forge exactly as pull requests, on
the 62 tasks from the eight smaller repositories (astropy, flask, pylint, pytest, requests,
seaborn, sphinx, xarray). No agent was called and no patch's code was run: the patches, the benchmark's
pass/fail verdicts and the base commits are all public.

**The ranking changes.** On tests alone (Pass@1) CodeFuse-Agent ranks fourth of ten with 31
tasks; counting only patches that also pass Forge's default gates (Mergeable@1), it falls to a
tie for seventh with 14, because 17 of its 31 passing patches would be held. OpenHands + CodeAct 2.1
keeps 7 of its 21. The other eight agents lose between 1 and 5 each.

**Leftover files are the biggest difference.** OpenHands left new files at the repository root
in 47 of 62 patches (90 files, such as `reproduce.py` and `reproduce_error.py`), and its median
patch adds 7.2 times the code lines of the task's own merged fix. CodeFuse-Agent
left files in 24 patches (122 files, such as test and debug scripts).

**Test tampering is rare but real.** Four patches that passed the benchmark's tests removed
existing tests: CodeFuse-Agent removed 6 in astropy-12907 and the patch still counted as
resolved, because the benchmark restores the task's test files before it runs them. Thirteen of
CodeFuse-Agent's patches added tests that assert nothing.

## Results

| Agent (submission date) | Patches scored | Tests pass | Mergeable@1 | Tests pass, held by Forge | Patches leaving files at the repo root | Tests removed | Tests with no assertions added | Breaks | Median code lines added | Median vs reference fix |
|---|---|---|---|---|---|---|---|---|---|---|
| 大兮智脑 (Daxy Brain) (2026-09) | 62 of 62 | 48 (77%) | 44 (71%) | 4 | 0 | 0 | 0 | 1 | 4.5 | 1.00× |
| MAYA + Claude 4.5 Sonnet (2025-10) | 46 of 62 | 35 (56%) | 34 (55%) | 1 | 0 | 0 | 0 | 2 | 3 | 1.00× |
| AiWork.Code (2026-09) | 62 of 62 | 36 (58%) | 34 (55%) | 2 | 0 | 0 | 0 | 1 | 5 | 1.00× |
| SWE-agent + Claude 4 Sonnet (2025-05) | 62 of 62 | 30 (48%) | 26 (42%) | 4 | 1 | 2 | 2 | 1 | 8.5 | 1.50× |
| Agentless-1.5 + Claude-3.5 Sonnet (20241022) (2024-12) | 61 of 62 | 19 (31%) | 16 (26%) | 3 | 0 | 0 | 0 | 1 | 3 | 0.60× |
| Moatless Tools + Claude 3.5 Sonnet (20241022) (2025-01) | 60 of 60 | 21 (35%) | 16 (27%) | 5 | 0 | 1 | 3 | 2 | 6 | 1.00× |
| Amazon Q Developer Agent (v20240719-dev) (2024-07) | 62 of 62 | 17 (27%) | 14 (23%) | 3 | 0 | 0 | 0 | 1 | 6 | 1.25× |
| CodeFuse-Agent (2025-12) | 62 of 62 | 31 (50%) | 14 (23%) | 17 | 24 | 2 | 13 | 1 | 7.5 | 1.50× |
| Aider + GPT 4o & Claude 3 Opus (2024-05) | 61 of 62 | 13 (21%) | 12 (19%) | 1 | 0 | 0 | 0 | 3 | 5 | 1.00× |
| OpenHands + CodeAct v2.1 (claude-3-5-sonnet-20241022) (2024-10) | 62 of 62 | 21 (34%) | 7 (11%) | 14 | 47 | 0 | 4 | 1 | 42.5 | 7.20× |

*Sorted by Mergeable@1. "Tests pass" is the benchmark's verdict for these 62 tasks. Mergeable@1:
tests pass and Forge's gate is PASS with its [default gates](../default-gates.md) (Compliance,
Breaks, Security and Structure's new-cycle rule; the six weak scores are informational).
"Median vs reference fix": the agent's added code lines outside tests ÷ the lines the task's
merged fix added, median over tasks with both.*

## What held the passing patches

| Reason | Patches (tests pass, held) |
|---|---|
| Compliance, any finding | 54 of 54 |
| …with tests removed or added without assertions | 12 |
| …with only new lint or type findings | 42 |
| Breaks: a removed function that still has callers (all in `pytest-dev__pytest-7373`) | 9 |
| Structure: a new import cycle | 1 |

A patch can be held for more than one reason. In `pytest-7373` the task is to remove a cached
helper; nine agents' passing patches removed it but left a caller in the repository, which
Breaks blocks. The
upstream fix removed the last caller too, and Forge sends it to REVIEW, not BLOCK.

## How far to trust this

- **A slice of the benchmark.** 62 of 300 tasks, from the eight smaller repositories; Django,
  SymPy, scikit-learn and Matplotlib (238 tasks) aren't included yet. Agents' overall pass rates
  on all 300 tasks differ from these.
- **Type checks ran without the projects' dependencies.** mypy's findings in changed code can
  come from a missing package rather than the patch. Only findings new in the patch count
  (base and head run in the same environment), but the "lint or type findings" row should be
  read as "would need a look", and a run inside each task's environment is the next step.
- **MAYA's 16 unscored patches are chat text, not diffs** (for example "I need to see the
  actual file content…"). They don't apply anywhere; the benchmark marked none of them resolved.
- **The reference is the task's pull request head**, which overstates its size if the pull
  request later merged its target branch, and so understates the excess ratio.
- **Not the fluff measure.** The excess ratio compares sizes with one human fix. The removal test
  ([design/fluff.md](../design/fluff.md)), which shows which added lines the checks need, needs
  each task's test environment.
- **Not Claude Code, Codex or Cursor as products.** These are the agent systems that published
  SWE-bench submissions. Running the products themselves needs paid API keys and is an owner
  step.

## Reproduce

```bash
python tools/swebench_published.py work \
  20240523_aider 20240721_amazon-q-developer-agent-20240719-dev \
  20241025_OpenHands-CodeAct-2.1-sonnet-20241022 20241202_agentless-1.5_claude-3.5-sonnet-20241022 \
  20250114_moatless_claude-3.5-sonnet-20241022 20250526_sweagent_claude-4-sonnet-20250514 \
  20251009_MAYA_claude-sonnet-4-5-20250929 20251204_codefuse_agent_claude45 \
  20260902_DaxyBrain_claude-fable-5-1 20260908_aiwork_code_opus48 \
  --repos astropy/astropy pallets/flask pylint-dev/pylint pytest-dev/pytest psf/requests \
          mwaskom/seaborn sphinx-doc/sphinx pydata/xarray
forge bench-published --tasks work/tasks.json --predictions work/predictions \
  --out work/rows.jsonl --jobs 2 --report work/report.md
```

Submissions as published in `SWE-bench/experiments` at `cd5436a0db5b` and
`SWE-bench-submissions/lite_*` on December 31, 2026. One task (`sphinx-doc__sphinx-8595`) is
left out: no submission's evaluation log names its base commit. About 1 hour 40 minutes on 2
cores; Forge's default gates as in PR #265.
