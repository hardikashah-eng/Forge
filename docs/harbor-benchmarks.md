# Compare agents on your repository

Use a trusted full Git clone of a Python project with pytest tests. You need Python 3.12+,
a local Linux Docker engine with Compose, and support for Harbor's network controls.
From the Forge checkout install the optional backend once.

```sh
python -m pip install -e '.[bench]'
forge agent compare --repo ../my-project --agents nop,oracle --limit 1 --out /tmp/controls
```

Choose a new output directory outside the target repository. Without --out, Forge creates
a private temporary directory and prints its path. The first run builds a Python 3.12
image with pytest 8.4.2. To supply project dependencies, use --image with a local image
based on python:3.12-bookworm containing git, pytest, timeout and a worker account
with UID 10001. Keep credentials out of images. Forge runs tests in a fresh container
as UID 10001 with networking disabled and with the repository root and src on PYTHONPATH.
It does not install dependencies from historical commits.

## How to read the controls

The nop control leaves the pre-fix tree untouched. Expect Pass@1 of zero. The oracle
receives the reference source patch. Expect Pass@1 of one for a reproducible task.
It can still fail policy. Neither control represents a coding model. No API key is used.
Use report.md for the comparison, report.json for per-attempt evidence, and coverage.json
for areas that the benchmark misses. Dataset exclusions are in dataset.json.

## Mine, import or plan separately

```sh
forge bench prepare --repo ../my-project --limit 10 --out /tmp/mined
forge bench import --format repo2bench ../dataset --repo ../my-project --out /tmp/imported
forge bench coverage --repo ../my-project --limit 20
forge bench plan --repo ../my-project --agents nop,oracle --trials 3 --limit 10
forge bench run --repo ../my-project --agents nop,oracle --resume --out /tmp/mined
```

Mining examines first-parent commits, including squash and ordinary commits. Each case
must change source and tests. Its tests must fail twice before and pass twice after
the change. Links, submodules and unsupported tests are excluded. The default prompt
comes from the commit message and can reveal implementation hints. Review it before
using the suite as an evaluation. Each accepted case goes into benchmark.v1 with hidden
tests and a Git bundle. Keep the bundle private. Only the base tree enters the agent image.

Repo2Bench import reads */task.toml metadata.commit_sha and metadata.parent_sha plus
instruction.md. It revalidates the original commit in your local history. It ignores
external Dockerfiles, patches and shell scripts. Use --dataset ../dataset on compare
to import and run in one command. This supports repository-backed tasks with matching
commits, not synthetic tasks or arbitrary Harbor packages.

Coverage counts top-level directories touched per in-scope change. A change can touch
more than one directory. An uncovered directory supplies no evidence for approval.

## Compare provider agents

Use credentials with external spending controls. Provider execution sends repository
context to the chosen provider. Check that the repository permits this. Forge requires
--allow-provider and the appropriate OPENAI_API_KEY, ANTHROPIC_API_KEY or GEMINI_API_KEY.
Do not put keys in configuration. Specify models as agent=provider/model or set
FORGE_CODEX_MODEL, FORGE_CLAUDE_CODE_MODEL and FORGE_GEMINI_CLI_MODEL. A reviewed
optional .forge/benchmark.yaml can provide defaults. Replace the example IDs.

```yaml
tasks: 5
trials: 2
models:
  codex: openai/MODEL_ID
  claude-code: anthropic/MODEL_ID
  gemini-cli: google/MODEL_ID
```

```sh
forge bench prepare --repo ../my-project --limit 5 --out /tmp/compare
# Review the prompts and write /tmp/reviewed-prompts.json before running.
forge agent compare --repo ../my-project --agents codex,claude-code,gemini-cli \
  --limit 5 --trials 2 --provider-cap 2 --budget 60 --allow-provider \
  --reviewed-prompts /tmp/reviewed-prompts.json --resume --out /tmp/compare
```

The example reserves 5 × 2 × 3 × $2. The declared per-attempt ceiling must be enforced
externally. The planner refuses a run above the aggregate budget. It cannot stop an
individual provider mid-request. Cost and tokens are Harbor-reported. Unknown prices
produce null totals. Agent installation can require internet. The agent phase requests
a provider allowlist, or no network for controls. These settings are requests, not
independent evidence of isolation. Use a trusted host and protect the output directory,
which can include private source and raw agent logs.

## Evidence and recovery

Forge collects the /app artifact before grading. It rejects missing artifacts and
links, reconstructs a binary Git diff including additions and deletions, and restores
hidden tests in a separate checkout. Pass@1 counts first hidden-check successes.
Mergeable@1 also requires a changed patch, a Forge PASS against the base policy and
no changes outside the reference footprint. The denominator includes all assigned
tasks. Cost per approved task includes all repeats and counts each approved task once.
The paired delta reports mean approval difference against the first agent across
repeats and the 2.5th and 97.5th bootstrap percentiles, resampling tasks together.
Small samples are diagnostic only. The report never updates the registry or merge gate.

Repeat the same command with --resume to reuse completed trials. A started trial
without a result is left incomplete to avoid billing twice. Use a fresh output for
a changed configuration. Regrade the retained controls without launching agents with

```sh
forge bench rejudge --repo ../my-project --agents nop,oracle --limit 1 --out /tmp/controls --resume
```

Only resume your own trusted output. The lock detects accidental changes to the suite
and dataset. It is not a signature on the output. Existing registry comparisons still
use forge agent compare --registry PATH NAME NAME.

For MCP, the server operator sets FORGE_BENCH_REPO to a trusted clone and optionally
FORGE_BENCH_REPORT to a specific report.json. Tools discover_benchmarks,
prepare_benchmark, estimate_benchmark_cost, run_benchmark, get_qualification_report
and requalify_agent expose discovery, planning and credential-free controls. Paid
execution remains explicit in the CLI. To run the live CI smoke test locally use
FORGE_HARBOR_LIVE=1 python -m pytest -q tests/test_harbor_bench.py.

Prompt screening checks literal changed reference-code and test fragments before
preparation. Rejected candidates are listed without the matching hidden text;
accepted candidates have a prompt hash and screening status in
`prompt-audit.json`. This is a heuristic, not human review or proof of no
leakage. Review prompts against the reference before trusting a comparison;
rewrite suspected prompts and prepare a fresh suite rather than overriding the
screen.

Paid provider execution requires an explicitly supplied JSON object mapping every
retained task commit SHA to its reviewed prompt SHA256, as recorded by prepare.
Review the exact prompts, then save that mapping separately. The receipt binds the
reviewed text but does not prove the review quality or authorize provider spending.
Credential-free nop/oracle controls do not require a review receipt.
