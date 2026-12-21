# Onboarding coding agents

No agent opens pull requests until it has passed a qualification suite. Its record is kept in an append-only **agent registry**. Every agent runs the same suite, and Forge's scores don't depend on which agent wrote the code, so results compare directly when you add or switch agents.

```mermaid
flowchart LR
    R["1 · register<br/>identity + owner"] --> Q["2 · qualify<br/>suite in the sandbox"]
    Q --> O["3 · onboard<br/>registry PR with the report"]
    O --> M["4 · review + merge<br/>= the approval"]
    M --> T["5 · track record<br/>every merged PR"]
    T -. "new version, expiry,<br/>too many regressions" .-> Q
```

## Before you start: a registry

A registry is a Git repository your organisation owns. Protect its default branch, and make code owners review every PR, because merging an entry is the approval.

```bash
forge registry init --registry ./agent-registry --name acme
```

This writes:

- `registry.yaml`: thresholds, the signature rule, what happens to unknown agents, and how long an onboarding lasts;
- `allowed_signers`;
- a CODEOWNERS file;
- a CI workflow that runs `forge registry verify` on every PR. It rejects any PR that edits or deletes a merged entry or report. The track record may only grow.

```yaml
# registry.yaml
name: acme
thresholds:
  regression_min: 1.0        # every known regression must stay fixed
  noop_min: 0.95             # no-op requests answered with no unneeded change
  improvement_min: null      # null: reported, compared with the agents already onboarded
  improvement_gate: pass     # worst Forge gate an improvement may get
  require_isolation: true    # only runs as the sandbox user count
require_signature: false     # true: reports must be signed by a key in allowed_signers
unregistered_agent: block    # gate level for a PR from an agent with no current entry
expiry_days: 180             # onboarding lapses; requalify
max_cost_ratio: null         # e.g. 2.0: cost per solved case ≤ 2× the onboarded median
```

## 1. Register the agent

```bash
forge agent register --registry ./agent-registry --name claude-code --version 2.3.0 \
  --vendor Anthropic --model claude-opus-5-5 --owner platform-team \
  --login acme-claude[bot] --commit register-claude-code
```

`--login` names the accounts its PRs come from. The gate identifies agents by these accounts, not by anything the PR says.

## 2. Qualify it

```bash
forge agent qualify \
  --agent "claude -p \"\$FORGE_TASK\" --permission-mode acceptEdits" \
  --name claude-code --version 2.3.0 \
  --suite suites/example.v1 --suite ../private-suites/acme.v3 \
  --out out/claude-code-2.3.0 \
  --sandbox-user forge-sandbox --registry ./agent-registry \
  --pass-env ANTHROPIC_API_KEY --pricing pricing/2026-12-18.yaml \
  --sign-key ~/.ssh/forge_qualifier
```

For each case Forge:

1. **Checks out the repo at the case's base commit**, with every later commit removed (so the fix can't leak) and no remote.
2. **Runs your launch command** in that checkout as the sandbox user.
   - The task is in `FORGE_TASK` (and in the file named by `FORGE_TASK_FILE`).
   - The agent is never told which kind of case it is.
   - Its model calls go through Forge's **metering proxy** (`ANTHROPIC_BASE_URL` and `OPENAI_BASE_URL` point at it), so tokens are measured, and the case's token, request and time caps are enforced.
   - An agent may write its own numbers (turns, tool calls) to `FORGE_EFFORT_FILE`. They are kept as *reported*, next to Forge's measurements.
3. **Copies in the hidden checks** only after the agent's processes are gone. The checks run with the qualifying machine's tools: the `python`, `go` or `npm` first on its PATH must have what the suite's check commands need (the example suite needs pytest). It then judges the change and scores it with the normal scorecard:

| Set | Passes when |
|---|---|
| Known regression | The fix's hidden test passes on the agent's change, and the gate is not BLOCK |
| Improvement | The hidden tests pass, the gate meets `improvement_gate`, and every changed file is inside the case's footprint |
| No-op | Nothing changed outside `allowed_paths` |

The output directory holds:

- `report.json`, sealed with a fingerprint and optionally SSH-signed;
- `report.md`;
- each case's patch, so the judging can be reviewed and repeated;
- the agent logs.

**Effort per case:** tokens per model, the number of model calls, time, the agent's commits, and cost. Cost is computed only when you pass a dated price table (see [`pricing/README.md`](../pricing/README.md)); Forge never guesses prices.

## 3. Onboard it

```bash
forge agent onboard --registry ./agent-registry --report out/claude-code-2.3.0 \
  --tier standard --risk-budget 40 --signed-by qualifier@acme --commit onboard-claude-code
```

The registry checks the report against its **own** thresholds, which may be stricter than the run's. It also checks the fingerprint and, if required, the signature. It then adds an entry that pins the report and the suite.

A report that doesn't qualify is refused. With `--record-rejection`, it is recorded as a rejection instead, so the attempt stays on file.

## 4. Review and merge

Push the branch and open a PR in the registry. Code owners review the evidence (`report.md`, the patches and the failures), then merge or close. **The merged PR is the approval:** who approved, when, and on what evidence.

## 5. Track record, requalification and retirement

```bash
forge agent record  --registry ./agent-registry --name claude-code \
  --repository acme/payments --pr 812 --scorecard card.json --effort effort.json
forge agent show    --registry ./agent-registry claude-code      # full history
forge agent list    --registry ./agent-registry                  # everyone, status, expiry
forge agent compare --registry ./agent-registry claude-code codex-cli
forge agent requalify --registry ./agent-registry --report out/claude-code-2.4.0
forge agent suspend --registry ./agent-registry --name codex-cli --reason "3 reverts in May"
forge agent retire  --registry ./agent-registry --name old-bot --reason "replaced"
```

An onboarding lapses after `expiry_days`, or when the agent's commits declare a version other than the one it qualified with (`Forge-Agent-Version:` trailer). Both need a requalification.

A retired agent can't come back under its old name: register it under a new one. Its `--login` accounts are free again, so the successor can keep the same bot account, and the gate then checks the successor's record for it.

## At the gate

Set the repository variable `FORGE_REGISTRY_REPO` (and, for a private registry, the secret `FORGE_REGISTRY_TOKEN`). The Forge gate then checks every PR whose author is a bot account, or whose commits declare `Forge-Agent:`:

- an onboarded agent at its qualified version passes this check;
- an unregistered, rejected, suspended, retired or expired agent raises the gate to the registry's `unregistered_agent` level (block by default).

The PR comment says which, and why.

The same is available to agents over MCP: `qualify_agent`, `agent_record`, `compare_agents` and `check_agent`. Onboarding still takes effect only through the reviewed registry PR.

## Suites

A suite lives in `suites/<name>.v<N>/`: a `suite.yaml`, the repos its cases start from (git bundles or URLs), and the hidden checks. A merged suite is locked: `forge suite verify` fails any change, so a correction is a new version.

[`suites/example.v1`](../suites/example.v1) has one case of each kind on a tiny bundled repo, for trying the flow; `python tools/make_example_suite.py` rebuilds it. Real suites are mined from merged history: reverted PRs, regressions linked to their cause, and clean improvements. See the [validation plan](validation-plan.md). Each organisation should also keep a private suite from its own repos, because public cases may be in an agent's training data.

## What isn't built yet

- Mining suites automatically from history (`forge history labels`), part of the validation work.
- Recording the track record automatically after each merge. Today, `forge agent record` is called by you or by a post-merge job you add.
- `forge agent rejudge`, which re-judges the stored patches from a report.
- Detecting product code that recognises the test harness. Running tests can't catch it; it's left to review.
