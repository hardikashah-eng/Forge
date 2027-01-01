# Forge

**Risk-aware merge control for agent-written PRs.**

Forge decides whether a change can merge based on three things: which agent wrote it, how the change was produced, and how critical the touched code is. It checks at push time and again at merge.

The score is **agent-blind and reproducible**: whichever coding agent writes the PR or calls the scorer, the same change gets the same score. That makes it a single ground truth for comparing PR quality across agents and for cutting fluff.

Every PR gets a **scorecard** of built-in dimensions, each with a locked formula in [`spec/scoring/`](spec/scoring/): risk, security (from trusted scanner reports), breaks, maintainability, reusability, complexity, readability, structure, scope and compliance (build, type, lint, test and language standards). Teams can add their own, such as a regulatory requirement, with one reviewed YAML file.

It ships with **one MCP server**, the core Forge skill and [optional automotive investigation skills](docs/automotive.md). First it scans a repo and drafts a risk profile. You review that draft, and the reviewed profile becomes the ground truth that every PR is judged against. Across repos, linked PRs are scored and merged as one change set, so risk adds up instead of hiding in pieces.

> **Status (December 2026):** the compliance gate and the scorecard are working and gate this repo's own PRs. The risk-profile workflow, agent permissions and validation against real regressions are next. See [Status](#status).

---

## Status

Kept current by every PR. To keep PRs from colliding, a PR changes only **its own step's paragraph** under [By roadmap step](#by-roadmap-step) (see [CONTRIBUTING.md](CONTRIBUTING.md)). Work in review: [open pull requests](https://github.com/hardikashah-eng/Forge/pulls).

### Working on `main`

| Area | What works | Where |
|---|---|---|
| Scorecard | Every built-in dimension (risk, security, breaks, maintainability, reusability, complexity, readability, structure, scope, compliance), each gated on its own, posted on every PR with `explain` output | `forge score`, `forge explain`, [`spec/scoring/`](spec/scoring/) |
| Locked formulas | Every dimension's 0–100 formula is a versioned spec file pinned by hash in code; any edit to a merged spec fails `forge spec verify` | [`spec/README.md`](spec/README.md) |
| Compliance, 5 languages | Python, Go, Rust, TypeScript, C/C++: pinned type check, lint and format; per-language best-practice rules; only failures the PR introduces count | [docs/compliance.md](docs/compliance.md), [`standards/`](standards/) |
| Quality dimensions, 5 languages | Risk, breaks, maintainability, reusability, complexity, readability, structure and scope measure Go, Rust, TypeScript and C++ as well as Python (spec v2); Python results identical to v1 | [`spec/scoring/`](spec/scoring/) |
| Test integrity | Tests removed, skipped, weakened, made trivial or added with no assertions, in every language | `forge check`, MCP `check_tests` |
| Test bypass and gate tampering | Tests switched off in CI or runner config, lower coverage thresholds, workflows that could fake the gate; blocked unless declared with `Forge-Test-Change:` | [docs/trust-model.md](docs/trust-model.md) |
| Trusted gate | Runs from the default branch (`workflow_run`), never executes PR code while scoring, fails closed, sets the **Forge compliance gate** status | [`.github/workflows/`](.github/workflows/) |
| Trusted test evidence | The gate runs the PR's code against the target branch's tests and runner config, as an unprivileged sandbox user, at base and head; new failures block, an edited test that fails goes to review, a weakened one blocks | [docs/trust-model.md](docs/trust-model.md#trusted-test-evidence) |
| Approval-bound gate | REVIEW stays *pending* until a permitted person approves that exact commit (or verdict); a configured agent registry fails closed; onboarded agents' risk budgets are enforced; Risk says when no reviewed risk profile exists | [docs/trust-model.md](docs/trust-model.md#human-approval-of-review) |
| Agent onboarding | `forge agent register` → `qualify` (known regressions, improvements, no-ops; tokens metered) → `onboard` into an append-only registry → track record; the gate checks PR authors against the registry when `FORGE_REGISTRY_REPO` is set | [docs/agents.md](docs/agents.md) |
| Multi-repo | Linked PRs scored as one change set; worst gate wins, risk adds up | `forge changeset`, MCP `score_change_set` |
| Agents | MCP server, a skill, and a Claude Code plugin | [`skills/forge/`](skills/forge/SKILL.md), [`.mcp.json`](.mcp.json) |
| Reproducibility | Same inputs, same fingerprint: 135 public PRs × 3 runs, 100% identical | [docs/baseline/](docs/baseline/) |

### By roadmap step

The steps of [docs/roadmap.md](docs/roadmap.md), in build order. ✅ on `main`, 🟡 partly, ⬜ not started.

#### 1. Hardening

✅ Fail-closed gate, trusted test evidence, approval-bound REVIEW, fail-closed registry, agent risk budgets (above). 🟡 Hardened sandbox: test evidence is cross-checked against what Forge sees from outside the run: a report that contradicts the test command's exit status, isn't a regular file or changes while it's read blocks the PR, and new tests that never ran are listed ([docs/evidence-crosscheck.md](docs/evidence-crosscheck.md)). `forge tests run` runs the tests in a private network namespace with no network, and setup reaches only the runner's package indexes through Forge's allowlisting proxy; the environment can't carry secrets, inherited descriptors are closed, and each run's evidence records the isolation in force. With no namespace available, a sandbox-user run is refused and any other run is marked untrusted ([docs/sandbox-network.md](docs/sandbox-network.md)). `forge mutate` and `forge coverage-map` run the PR's code in the same sandbox, with the same options, and record it in their evidence ([docs/sandbox-mutate.md](docs/sandbox-mutate.md)). `forge agent qualify` runs each hidden check in the same sandbox with no network and a fresh home, never the agent's, records the isolation per case and in the sealed report, and a report whose checks ran with the network open can't qualify an agent or be onboarded ([docs/qualify-isolation.md](docs/qualify-isolation.md)). ⬜ The agent's own run in qualification reaching only its model provider through the metering proxy; raw reports kept with the evidence; then containers or microVMs.

#### 2. Proof: outcomes, backtest, shadow mode

🟡 `forge outcomes` (MCP `label_outcomes`) labels every merged PR from git history alone as reverted, regression-linked or SZZ-traced; `forge backtest` scores merged PRs exactly as the gate would have and reports catch rate, review load, precision, lift over size and churn, AUC per dimension and positives by Risk decile ([validation-plan.md §7](docs/validation-plan.md#7-build-and-schedule)). Shadow mode (`gate.mode: shadow`) scores and posts every PR without holding it; every scorecard records its verdict and has a *Disagree with this verdict?* link that files a `forge-feedback` issue; `forge shadow-report` grades recorded verdicts of merged PRs against the outcome ledger ([docs/shadow-mode.md](docs/shadow-mode.md)). `forge replay` replays every reverted or regression-linked PR plus a seeded, weighted sample of the rest, resumes where it stopped and scores PRs in parallel (`--jobs`); every rate is weighted to stand for the full history ([docs/proof-replay.md](docs/proof-replay.md)). `forge calibrate` fits anchors, weights and review thresholds on backtest rows pooled across repos, split by merge time, evaluates once on the newest 20% against PR size, and refuses to fit with too few positives ([validation-plan.md §7](docs/validation-plan.md#7-build-and-schedule)). The manual *Proof replay* workflow runs it over the Tier A repos on GitHub's runners, and `forge proof-report` pools the results into a report of each dimension's AUC against PR size, with a gating or informational verdict ([docs/publishing-proof.md](docs/publishing-proof.md)). `forge review-history` adds R1, PRs a reviewer sent back (changes requested, or reviewed again after a push), as a separate, far more common label; the proof report compares each dimension against it beside the headline ([docs/review-label.md](docs/review-label.md)). A dimension that policy marks `informational` is still scored and shown but never gates, and `forge propose-demotions` drafts that policy from the report's verdicts ([docs/demotion.md](docs/demotion.md)). The first report ([docs/proof/2026-12-20.md](docs/proof/2026-12-20.md), 1,177 PRs from 11 repositories, replayed December 20) found that no dimension beats PR size yet: each is informational, and Risk ranks below chance. ⬜ Demoting the dimensions it finds wanting; the Risk leakage test.

#### 2a. JavaScript

🟡 The code model reads `.js`, `.mjs`, `.cjs` and `.jsx` as TypeScript's untyped subset (JSX parses in any of them), so every quality dimension scores a JavaScript change as it scores TypeScript, by the same specs; JavaScript and TypeScript share names and one import graph; Jest and Vitest test files count as tests, and minified and bundled files are never scored ([docs/javascript.md](docs/javascript.md)). Compliance checks JavaScript with pinned `tsc --checkJs`, ESLint and Prettier under reviewed `standards/javascript.yaml`: `eval` blocks, inferred type errors are hygiene, what ESLint proves wrong is a defect, and test integrity covers JavaScript tests ([docs/javascript-compliance.md](docs/javascript-compliance.md)). ⬜ CommonJS exports as public API, and JavaScript in outcome labels.

#### 3. Risk profiling

🟡 Risk reads a reviewed `.forge/risk-profile.yaml` and says when there is none; policy can require one. `forge scan-repo` and `forge propose-profile` (MCP `scan_repo`, `propose_profile`) draft it from history: bug fixes, churn, how many files use each one, sensitive names and CODEOWNERS, with a reason and a confidence per rule; a person reviews it before it's used ([docs/risk-profile.md](docs/risk-profile.md)). `forge detect-drift` (MCP `detect_drift`) compares the reviewed profile with a fresh draft and with PRs reverted since the review, and proposes raises for new hot spots and reverted low-rated files; cooled areas are reported but never lowered, and the live profile is never written ([docs/drift.md](docs/drift.md)). `forge propose-standards` (MCP `propose_standards`) reads the repo's own ruff, ESLint (JSON/YAML only; JavaScript configs are never run), golangci-lint, clippy and clang-tidy configs and drafts each language's standards from them: line length, target version and the codes the repo switches off, each with its source file, so Forge doesn't flag what the linter deliberately allows; loosening a defect-tier check is left for a person to decide ([docs/linter-configs.md](docs/linter-configs.md)). ⬜ Adopting each repo's type-check config (mypy, tsc).

#### 4. Risk-based auto-approval

🟡 Off by default. `dry_run` says on every scorecard whether Forge would approve and every reason it wouldn't; `approve` submits an approving review of the exact head commit, and a person merges. Only PASS PRs from allowed authors (onboarded agents by default) that touch only low-criticality, unprotected paths (CODEOWNERS included), under a size limit, with a reviewed risk profile ([docs/auto-approval.md](docs/auto-approval.md)). ⬜ Merge mode, the agreement report and the automatic stop on reverts.

#### 5. Evidence adapters

🟡 A **Security** dimension scores SARIF findings (Semgrep, CodeQL, osv-scanner, Trivy…) on the lines a PR added, with a locked formula; named reports that can't be read fail closed (`forge score --sarif`, `FORGE_SARIF`, MCP `score_pr(sarif_paths=…)`). `--advisory` shows LLM-reviewer or other findings on the scorecard, never scored and never in the fingerprint. Changed-line coverage from Cobertura (`FORGE_COVERAGE`). See [docs/evidence.md](docs/evidence.md). ⬜ A trusted scanner and coverage job in the gate; LCOV.

#### 6. Provenance

🟡 Who wrote each added line (AI, human, mixed or unknown, and which agent), read from Agent Trace records and Git AI notes and traced through later edits with `git blame`; `forge score --provenance`, MCP `provenance_report`; shown, never scored ([docs/provenance.md](docs/provenance.md)). Which commits in a PR an agent made (agent, mixed, bot or unknown, with the evidence: commit identity, `Co-authored-by:` and `Forge-Agent:` trailers, line records), so agent fix commits in a person's PR are visible; `--rescore` scores Compliance after each agent commit and its parent and lists the findings it added; `forge agent-commits`, `forge score --agent-commits`, MCP `agent_commits`; shown, never scored or gated ([docs/agent-commits.md](docs/agent-commits.md)). ⬜ Fetching notes in the gate; applying the registry check to every agent that made a commit, not only the PR author; signed agent execution provenance (designed in the doc; today identity comes from bot accounts and declared `Forge-Agent:` trailers).

#### 7. Platforms

✅ GitHub. 🟡 Bitbucket Cloud: `forge post-bitbucket` posts the same scorecard as a PR comment and sets a *Forge compliance gate* build status; REVIEW stays in progress until people approve after the head commit; the registry check works as on GitHub. The gate runs from a separate trusted repository, because Bitbucket runs PR pipelines from the PR's branch ([docs/bitbucket.md](docs/bitbucket.md)). GitLab (gitlab.com and self-managed): `forge post-gitlab` posts an MR note and a commit status the same way ([docs/gitlab.md](docs/gitlab.md)). Opt-in GitHub App auth for the gate: `forge app-token` trades the report job's Actions OIDC token, at an exchange service the owner runs, for a one-repository, one-hour installation token with two permissions, so no App key is stored in the repo ([docs/github-app-auth.md](docs/github-app-auth.md)). ⬜ Auto-approval and trusted evidence jobs on Bitbucket and GitLab; fork PRs.

#### 8. Anti-gaming depth

🟡 Clone detection, Breaks, scope fluff and test-integrity anti-gaming. Custom dimensions: reviewed YAML files in `.forge/dimensions/`, read from the target branch, scored with `weighted` or `penalty` methods by built-in collectors (`profile_criticality`, `diff_stats`, `history`, `requirement_ids`, `file_present`, `pattern`); `forge dimensions check` validates them ([docs/dimensions.md](docs/dimensions.md)). Mutation testing on changed Python lines: `forge mutate` (MCP `mutation_report`) runs the trusted tests once per mutant, reports a changed-line mutation score, the mutants no test caught and new tests that catch none; `forge score --mutation-evidence` shows it, never scored or gated ([docs/mutation-testing.md](docs/mutation-testing.md)). Per-test coverage map: `forge coverage-map` (MCP `coverage_map`) records which repo lines each pytest test executes, sealed and identical from run to run, and `forge mutate` uses it to run each mutant against only the tests that execute its line, with the same verdicts ([docs/coverage-map.md](docs/coverage-map.md)). ⬜ Mutation testing in the gate's sandbox job and for other languages; the remaining collectors (`coverage`, `rule_pack`, `reviewers`, `command`…); the fluff measure in [docs/design/fluff.md](docs/design/fluff.md).

#### 9. Cross-repo enforcement and dashboard

🟡 Change-set scoring and `forge agent compare`. Linked PRs merge together or not at all: `forge linked-merge` holds every member's *Forge linked merge* status (GitHub and GitLab) until the whole set is approved, green and mergeable at the scored commits; a push to any member resets all, the status names the member that blocks and the merge order, and a member merged alone flags the set as broken on the others. Forge never merges ([docs/linked-merge.md](docs/linked-merge.md)). ⬜ Bitbucket members and a reference gate workflow for linked merges; governance dashboard.

---

## Architecture

```mermaid
flowchart LR
    subgraph S1["1 · Agent writes the change"]
        ID["Agent identity<br/>agent tied to requesting human,<br/>scoped token"]
        EV["Session evidence<br/>prompts, tool calls, tests run after<br/>last edit, test tampering, requirement IDs"]
        AT["Line attribution<br/>Agent Trace / git-ai:<br/>which lines each agent wrote"]
    end

    subgraph S2["2 · Push gate"]
        PG["NEW: push-time scope check<br/>risk profile ∩ agent tier decides<br/>whether the agent gets a write token"]
        BR["Branch rules<br/>required checks enforce the outcome"]
    end

    subgraph S3["3 · Risk engine"]
        RP["NEW: risk-profile manifest<br/>risk-profile.yaml: folder → file → function<br/>scores 0–1, most specific wins, read from main"]
        LK["Likelihood score<br/>history, blast radius, coverage<br/>(opendrs / CodeScene style)"]
        AS["NEW: minimality / fluff scoring<br/>intent vs diff, incidental lines,<br/>cumulative risk per ticket"]
    end

    subgraph S4["4 · Merge decision"]
        LOW["Low: auto-merge<br/>green CI, evidence complete,<br/>inside agent's budget"]
        MID["Medium / high: human review<br/>code owner, + safety owner<br/>and HIL run when high"]
        CAP["NEW: block above cap<br/>caps per path and agent tier<br/>(identity sets the cap, never the score)"]
        PACK["NEW: evidence pack<br/>requirement → prompt → diff → tests<br/>→ HIL → approver (ISO 26262)"]
    end

    subgraph S5["5 · Learn from outcomes"]
        FB["NEW: feedback loop<br/>reverts, HIL regressions, incidents<br/>re-tier agents, retrain the model"]
        HA["Harness advice<br/>outcomes become harness fixes"]
    end

    S1 --> S2 --> S3 --> S4
    S4 --> FB
    FB -. "re-tier, retrain" .-> AS
    FB -.-> HA

    classDef new fill:#f6b26b,stroke:#b45f06,color:#000
    class PG,RP,AS,CAP,PACK,FB new
```

Orange boxes are what no existing tool ships today. Everything else already exists and plugs in. This is the target architecture; [Status](#status) says which parts are built.

### What exists vs what Forge adds

| Already exists | Forge adds |
|---|---|
| PR risk scores (Meta DRS, DRS-OSS, opendrs, CodeScene) | A **human-reviewed** risk profile per folder, file and function as ground truth |
| Path rules (CODEOWNERS, Gitar, Unblocked, gitStream) | Numeric criticality with precedence, combined with history-based likelihood |
| AI line attribution (Agent Trace, git-ai) | One reproducible score for every agent, so PRs from different agents compare fairly |
| Agent identity and permissions | Push-time scope checks driven by risk, plus per-agent risk budgets |
| — | Minimality (intent vs diff), cross-repo change-set aggregation, audit evidence packs |

---

## How it works: profile first, then judge PRs

```mermaid
flowchart LR
    subgraph P1["Phase 1 · Establish the risk profile (once, then on drift)"]
        direction LR
        A1["scan_repo<br/>git history, bug-fix commits,<br/>dependency graph, coverage, CODEOWNERS"]
        A2["propose_profile<br/>draft risk-profile.yaml:<br/>score + reason per path"]
        A3["You review it<br/>accept, edit or override;<br/>skill asks only about uncertain ones"]
        A4["Commit to main<br/>reviewed profile = ground truth"]
        A1 --> A2 --> A3 --> A4
    end

    subgraph P2["Phase 2 · Judge every PR"]
        direction LR
        B1["judge_pr<br/>load profile from main,<br/>score diff, check evidence"]
        B2["Scorecard with reasons<br/>built-in + custom dimensions, each gated"]
        B3["Enforce<br/>GitHub check / Bitbucket merge check:<br/>allow, review or block"]
        B4["detect_drift<br/>new hot spots, reverts →<br/>propose profile updates"]
        B1 --> B2 --> B3 --> B4
    end

    A4 --> B1
    B4 -. "back to review" .-> A3
```

The profile never changes silently. Drift only *proposes* updates, and they go through the same human review.

### `risk-profile.yaml` (draft schema)

```yaml
version: 1
default: 0.2                 # score for paths that match nothing
rules:                       # most specific match wins
  - path: "src/**"
    score: 0.4
  - path: "src/control/brake/**"
    score: 1.0
    reason: "ASIL-D, shipped feature"
    reviewed_by: "hardik"
  - path: "src/control/brake/arbiter.cpp::select_torque"
    score: 1.0
    reason: "single point of failure"
  - path: "tools/**"
    score: 0.1
agents:                      # identity picks the cap, never the score
  trusted:   { max_risk: 70 }
  default:   { max_risk: 40 }
  untrusted: { max_risk: 20 }
gates:                       # per dimension, 0-100; overrides the draft defaults
  risk:            { review_above: 40, block_above: 85 }   # block needs a logged, expiring waiver
  breaks:          { block_above: 0, allow_declared: true }
  maintainability: { review_below: 60 }
  reusability:     { review_below: 50 }
  complexity:      { review_if_increase_pct: 20 }
  readability:     { review_below: 60 }
  structure:       { block_on_new_cycles: true }
  scope:           { review_if_fluff_pct: 15 }
  compliance:      { review_below: 80 }       # build and new test failures always block
standards: .forge/standards/   # per-language checks and best-practice rules (see docs/compliance.md)
dimensions: .forge/dimensions/ # custom dimensions, e.g. regulatory (see docs/dimensions.md)
fluff:
  exclude: ["**/generated/**", "third_party/**"]
scorer:
  version: "0.1.0"           # pinned; part of every verdict's fingerprint
```

### The PR scorecard

Every PR presents its own scorecard: the built-in dimensions, each scored 0–100 and posted on the PR, plus any custom dimensions the repo adds.

| Dimension | Better | Measured from (deterministic, no LLM) | Default gate (draft) |
|---|---|---|---|
| **Risk** | Lower | Profile criticality × likelihood (history, blast radius, test gaps, change type) | Review > 40, block > 85 |
| **Breaks** | Zero | Changed or removed public APIs that have callers, deleted or weakened tests, schema and config contract changes | Block if > 0 unless declared in the PR |
| **Maintainability** | Higher | Coverage of changed lines, tests and docs shipped with the change, new dependencies | Review below 60 |
| **Reusability** | Higher | Duplicated code added, existing utilities reimplemented, new shared interfaces documented and tested | Review below 50 |
| **Complexity** | Lower | Cyclomatic and cognitive complexity change in touched functions | Review if it rises > 20% |
| **Readability** | Higher | Function length, nesting depth, naming and lint rules, comments on non-obvious logic | Review below 60 |
| **Structure** | Higher (modular) | Layer violations, new dependency cycles, imports of other modules' internals, file cohesion | Block on new cycles |
| **Scope** | Narrower | Modules touched vs the task, fluff ratio (incidental lines), size vs similar past PRs | Review if fluff > 15% |
| **Compliance** | Higher | New build, type-check, lint, format and test failures, plus language standards rules; each subtracts points, per language | Block on build or test failure; review below 80 |
| *Custom* (e.g. ISO 26262) | As defined | Any deterministic signal: requirement traceability, rule packs, evidence files, required reviewers | As defined |

**How each 0–100 is calculated:** every dimension normalizes a few measured signals between a good and a bad anchor, weights them, and scales to 0–100, rounding once at the end. The full formulas, anchors, weights and a worked example are in [docs/scoring.md](docs/scoring.md). Compliance penalties and the per-language standards are in [docs/compliance.md](docs/compliance.md), and adding your own dimension is in [docs/dimensions.md](docs/dimensions.md). Anchors and weights live in the reviewed profile, so changing them changes the fingerprint.

Rules for the scorecard:

- **Each dimension gates on its own.** There is no blended average, so a strong score in one dimension can't hide a bad one.
- **No double counting.** Complexity and readability are measured on their own; maintainability covers tests, docs and dependencies only.
- **Breaks is a count, not a percentage.** Any unplanned break blocks; a break declared in the PR (with its migration) goes to review instead.
- **Aggregation keeps each dimension separate.** Across a multi-repo change set, the worst Risk, Breaks and Structure win; Scope adds up.
- **Every number traces back.** `explain_score` lists the files, functions and profile entries behind each dimension.

Example PR comment:

```text
Forge scorecard  ·  scorer 0.1.0  ·  profile a1b2c3d  ·  fingerprint 9f4e…
Risk            62  ▲ review   touches src/control/brake/** (criticality 1.0)
Breaks           0  ✓
Maintainability 71  ✓          changed-line coverage 84%
Reusability     44  ▲ review   re-implements utils/clamp.cpp::clamp()
Complexity      +8% ✓
Readability     77  ✓
Structure       90  ✓
Scope           68  ✓          fluff 9%, 1 extra module, 1.9× typical size
Compliance      85  ✓          C++: 1 type error, 2 lint warnings, 1 rule warning · Python: clean
ISO 26262       74  ▲ review   2 of 5 changed ASIL units lack a REQ- link
Verdict: REVIEW (code owner + safety owner)
```

### Determinism contract

The score is the same no matter which agent wrote the PR or which agent calls `judge_pr`:

- **Pinned inputs:** base SHA, head SHA, profile SHA (from main), scorer version, and a history snapshot ID. Change any of them and the verdict says so.
- **Canonical diff:** formatting-only hunks are detected by AST comparison, and generated or vendored paths are excluded by the profile. Two agents' diffs that differ only in whitespace score the same.
- **No LLM and no network in the score path.** Weights live in the profile, not in a prompt. An LLM only drafts the human-readable reasons, and those are never scored.
- **Agent-blind:** the author's identity is not a scoring input. Identity only selects which cap applies.
- **Fingerprint:** every verdict carries a hash of its inputs and output, so CI can re-run it and prove the score wasn't changed.

---

## Multi-agent: one ground truth for PR quality

```mermaid
flowchart LR
    AG["Any coding agent<br/>Claude Code, Codex, Cursor, Copilot,<br/>in-house agents"]
    PRE["Pre-flight judge_pr<br/>agent scores its own diff<br/>and trims fluff before opening the PR"]
    J["judge_pr in CI<br/>pinned inputs, no LLM,<br/>same score + fingerprint"]
    CMP["compare_agents<br/>per agent, per task type:<br/>every scorecard dimension + reverts"]
    POL["Policy<br/>agent tier picks the cap;<br/>tiers move with track record"]

    AG --> PRE --> J --> CMP --> POL
    POL -. "re-tier" .-> AG

    classDef new fill:#f6b26b,stroke:#b45f06,color:#000
    class PRE,J,CMP new
```

- **Fluff score:** share of lines the task didn't need (formatting churn, unrelated refactors, dead or untested additions, scope outside the declared components). Lower is better.
- **Fair comparison:** compare agents per task type, or on the same task run by several agents, so a hard ticket doesn't make one agent look worse.
- **Pre-flight:** agents call `judge_pr` on their local diff before pushing. The score they see is the score CI will compute, so trimming fluff pays off immediately.

---

## Multi-repo: aggregate risk across a change set

```mermaid
flowchart LR
    RA["Repo A PR<br/>scored against A's profile"]
    RB["Repo B PR<br/>scored against B's profile"]
    RC["Repo C PR<br/>scored against C's profile"]
    CS["Link into one change set<br/>same ticket ID, agent session<br/>or branch name"]
    REG["Org profile registry<br/>each repo's reviewed profile,<br/>org overlay, cross-repo dep graph"]
    BLAST["Cross-repo blast radius<br/>changed API in A raises risk<br/>for consumers in B and C"]
    AGG["Aggregate risk<br/>whole set scored as one change"]
    V["One verdict, enforced together<br/>all linked PRs merge or none"]

    RA --> CS
    RB --> CS
    RC --> CS
    REG --> BLAST --> AGG
    CS --> AGG --> V

    classDef new fill:#f6b26b,stroke:#b45f06,color:#000
    class CS,REG,BLAST,AGG,V new
```

**Aggregation rules**

- Take the maximum, never the average: one critical repo sets the floor.
- Each extra critical repo touched raises the score.
- Shared libraries and safety-critical repos set org-wide floors.
- Caps apply to the set as a whole and to each PR.
- Partial merges are blocked: every member's *Forge linked merge* status stays pending until the whole set can merge ([docs/linked-merge.md](docs/linked-merge.md)).

Linking also closes the PR-splitting loophole, where a risky change is cut into small PRs to slip under the cap.

---

## Packaging

**Planned MCP tools** (the shipped ones are listed in [Getting started](#getting-started))

| Tool | Purpose |
|---|---|
| `propose_standard_change` / `render_standards` | Change and publish each language's best-practice rules |
| `propose_dimension` / `backtest_dimension` | Add a custom dimension (e.g. regulatory) and test it on past PRs before enforcing it |

**Skill:** walks you through reviewing the drafted profile, then sets up the PR check.

Runs locally or in CI. Bitbucket and GitHub merge checks are both targets.

---

## Rollout

1. Run in **shadow mode** for 4–6 weeks: score PRs, block nothing.
2. Compare flagged PRs with actual reverts and HIL regressions, then tune caps.
3. Turn on enforcement, starting with untrusted agents and the most critical paths.

Success measures: fewer reverts and HIL regressions on agent PRs, and fewer review hours spent on low-risk ones.

---

## Getting started

**Quickstart (Forge Lite, about five minutes)**

```bash
pip install "git+https://github.com/hardikashah-eng/forge"
forge init            # writes .github/workflows/forge.yml (10 lines, pinned) and .forge/policy.yaml
git add .github/workflows/forge.yml .forge/policy.yaml && git commit -m "Add Forge Lite"
```

Open a pull request with those two files and its own run posts the first scorecard. Lite scores Compliance (lint, types, format, test integrity, test bypass) and Scope with `forge score --lite`: no risk profile to review, no sandbox user, no test run, nothing copied from this repo. It starts in shadow mode (posts, never fails the check). It runs on `pull_request`, so it is a check for day one, not the trusted gate; [docs/lite.md](docs/lite.md) says what that means and how to move to the full gate.

**Compliance** covers Python, Go, Rust, TypeScript and C/C++:

- New type-check, lint and format failures cost points (mypy/ruff, go build/vet/gofmt, clippy/rustfmt, tsc/ESLint/Prettier, clang/clang-tidy/clang-format, all pinned). Failures already present at the base are free.
- Removing, skipping or weakening tests is caught in every language, including assertions that can never fail and new tests that assert nothing (test integrity).
- Changes that switch tests off without touching them (a CI test step removed or made to ignore failure, test filters, runner exclusions, lower coverage thresholds) are caught as **test bypass** and blocked unless declared with a `Forge-Test-Change:` trailer.
- Best-practice rules per language are reviewable YAML in [`standards/`](standards/); rules Forge can't check yet are listed on the PR for a human, never silently skipped.
- Findings are weighed by tier: **defects** in full, **hygiene** and **cosmetic** findings capped, so style noise never outweighs a real bug.
- It **fails closed**: changed code Forge can't score, a tool at the wrong version or a check that can't run is reported as incomplete evidence and goes to review or blocks; it never passes silently.
- Standards and policy come from the **target branch tip**, never from the PR. Check tools never import code from the PR.

See [docs/trust-model.md](docs/trust-model.md) for the guarantees and [docs/roadmap.md](docs/roadmap.md) for what comes next.

**Scorecard**

`forge score` runs every dimension on the same inputs and posts one scorecard per PR. Each dimension's formula lives in a locked spec file under [`spec/scoring/`](spec/scoring/), which no PR can change (see [`spec/README.md`](spec/README.md)). `forge explain <dimension>` shows how a score was calculated: each signal's measured value, its anchors, weight and the points it moved.

**Command line**

```bash
pip install "git+https://github.com/hardikashah-eng/forge"
forge check --base origin/main --head HEAD            # exit 1 when the gate is BLOCK
forge check --base origin/main --fail-on review      # stricter: also fail on REVIEW
forge check --base origin/main --json                # full verdict with fingerprint
forge score --base origin/main                        # every dimension, one gate
forge explain compliance --base origin/main --formula # how one score was calculated
forge spec verify --base origin/main --head HEAD      # fail if a locked spec changed
forge tests run --base origin/main --allow-exec --out tests.json   # trusted test evidence (sandbox)
forge score --base origin/main --test-evidence tests.json          # score with the evidence
forge baseline https://github.com/pallets/flask --count 20 --runs 3   # replay merged PRs
forge agent qualify --agent "<launch command>" --name my-agent --version 1 \
  --suite suites/example.v1 --out out/ --sandbox-user forge-sandbox   # onboarding, see docs/agents.md
```

**GitHub Actions**

The gate runs from the **default branch** so a PR can't change it. GitHub blocks `pull_request_target` on public repos by default (since December 2, 2026), so Forge uses two workflows:

1. [`forge-request.yml`](.github/workflows/forge-request.yml) runs on `pull_request` with no permissions. Its only job is to start the gate.
2. [`forge-gate.yml`](.github/workflows/forge-gate.yml) runs on `workflow_run`, always from the default branch, in four jobs:
   - **find**: looks up the PR by its head commit through the API.
   - **tests**: runs the PR's code against the target branch's tests and runner config, as an unprivileged sandbox user with no secrets, at both base and head (`forge tests run`). A test that newly fails blocks the PR, and a weakened test can't hide a broken change. See [trusted test evidence](docs/trust-model.md#trusted-test-evidence).
   - **score**: read-only token. Fetches the PR head as data and scores it with the test evidence; PR code is never executed here.
   - **report**: never touches PR code. Posts the scorecard and sets the **Forge compliance gate** commit status.

Copy both files, then make **Forge compliance gate** a required status check and require code-owner review for `.github/` and `.forge/`. If a PR deletes or renames the request workflow, the gate never reports, so the PR can't merge.

The scorecard is posted on the PR as one comment that updates on every push, and written to the job summary.

**MCP server and skill** (any coding agent)

```bash
pip install "forge-pr[mcp] @ git+https://github.com/hardikashah-eng/forge"
forge-mcp      # stdio MCP server
```

Or point an MCP client at [`.mcp.json`](.mcp.json) (runs it with `uvx`). The repo is also a Claude Code plugin ([`.claude-plugin/`](.claude-plugin/)) bundling the server with the [`forge` skill](skills/forge/SKILL.md), which tells the agent to check tests, score and fix before opening a PR.

One tool per row, in alphabetical order:

| Tool | What it does |
|---|---|
| `agent_commits` | Which commits in a change an agent made, with the evidence, and Compliance after each agent commit; shown, never scored ([docs/agent-commits.md](docs/agent-commits.md)) |
| `agent_record` | An agent's registry history: qualifications, decisions, track record ([docs/agents.md](docs/agents.md)) |
| `analyze_drive_replay` | Compare exported DRIVE timing and fallback evidence with the [automotive skills](docs/automotive.md) |
| `check_agent` | Whether PRs from an account may merge: onboarded, current, the qualified version |
| `check_compliance` | Type, lint, format, rules and test integrity per language, plus test bypass |
| `check_tests` | Fast, tool-free: tests removed, skipped or weakened, and tests switched off in CI/config |
| `compare_agents` | Agents side by side: qualification results, tokens, cost, time and track record |
| `coverage_map` | Which lines each Python test executes, and the changed lines no test executes; shown, never scored ([docs/coverage-map.md](docs/coverage-map.md)) |
| `detect_drift` | Where the reviewed risk profile no longer fits: hot spots, reverts, stale rules, with a proposal |
| `explain_score` | Why a dimension scored what it did, signal by signal |
| `get_formula` | A dimension's locked 0–100 formula |
| `label_outcomes` | What happened to each merged PR: reverted, regression-linked or SZZ-traced |
| `list_dimensions` | The dimensions and their specs |
| `list_languages` | Languages and their pinned tools |
| `list_standards` | Each language's rules and which ones are enforced |
| `mutation_report` | Mutation testing on the changed Python lines: which small breaks the tests catch; shown, never scored ([docs/mutation-testing.md](docs/mutation-testing.md)) |
| `propose_profile` | Draft a risk profile with a reason and confidence per rule, for review |
| `propose_standards` | Draft each language's standards from the repo's own linter configs, for review |
| `provenance_report` | Who wrote each added line (AI, human, mixed, unknown) from Agent Trace and Git AI records |
| `qualify_agent` | Run an agent on a qualification suite in the sandbox |
| `run_tests` | Run the tests the way the gate does, as a local preview (results count as untrusted) |
| `scan_repo` | The riskiest-looking files from history: bug fixes, churn, fan-in, tests, owners |
| `score_change_set` | Linked PRs across repos scored as one change |
| `score_pr` | The full scorecard CI will post, with one gate and fingerprint |
| `verify_specs` | Fail a change that edits a locked spec |

`allow_exec` (MCP) and `--allow-exec` (CLI) let Rust's clippy compile the crate, which runs its build scripts; use them only in a sandbox.

**Changing the rules for your repo**: add `.forge/standards/python.yaml` and `.forge/policy.yaml` and merge them through review. This repo's own [`.forge/`](.forge) is an example.

---

## License

Forge is licensed under the [Apache License, Version 2.0](LICENSE). See [NOTICE](NOTICE).
