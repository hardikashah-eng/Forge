# Forge

**Risk-aware merge control for agent-written PRs.**

Forge decides whether a change can merge based on three things: which agent wrote it, how the change was produced, and how critical the touched code is. It checks at push time and again at merge.

The score is **agent-blind and reproducible**: whichever coding agent writes the PR or calls the scorer, the same change gets the same score. That makes it a single ground truth for comparing PR quality across agents and for cutting fluff.

It ships as **one MCP server plus one skill**. First it scans a repo and drafts a risk profile. You review that draft, and the reviewed profile becomes the ground truth that every PR is judged against. Across repos, linked PRs are scored and merged as one change set, so risk adds up instead of hiding in pieces.

> Status: design. This README is the architecture; code comes next.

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

Orange boxes are what no existing tool ships today. Everything else already exists and plugs in.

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
        B2["Verdict with reasons<br/>risk, minimality, maintainability"]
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
agents:                      # risk budget per agent tier
  trusted:   { max_score: 0.7 }
  default:   { max_score: 0.4 }
  untrusted: { max_score: 0.2 }
caps:
  block_above: 0.85          # needs a logged, expiring waiver
  review_above: 0.4
fluff:
  max_incidental_ratio: 0.15 # formatting churn, unrelated refactors
  exclude: ["**/generated/**", "third_party/**"]
scorer:
  version: "0.1.0"           # pinned; part of every verdict's fingerprint
```

### Scores per PR

- **Risk:** profile criticality × likelihood (history, blast radius, test gaps, change type).
- **Minimality:** share of incidental lines (formatting, unrelated refactors, dead additions) and scope outside the task.
- **Maintainability:** complexity change, coverage of changed lines, tests modified or deleted, breaking API changes, new dependencies.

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
    CMP["compare_agents<br/>per agent, per task type:<br/>risk, fluff, maintainability, reverts"]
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
- Partial merges are blocked.

Linking also closes the PR-splitting loophole, where a risky change is cut into small PRs to slip under the cap.

---

## Packaging

**MCP server tools**

| Tool | Purpose |
|---|---|
| `scan_repo` | Mine history, dependencies, coverage and ownership |
| `propose_profile` | Draft `risk-profile.yaml` with a reason for each score |
| `judge_pr` | Score one PR against the reviewed profile |
| `judge_change_set` | Score linked PRs across repos as one change |
| `detect_drift` | Propose profile updates from new hot spots and reverts |
| `explain_score` | Show which profile entries and signals drove a verdict |
| `compare_agents` | Rank agents on risk, fluff and maintainability per task type |

**Skill:** walks you through reviewing the drafted profile, then sets up the PR check.

Runs locally or in CI. Bitbucket and GitHub merge checks are both targets.

---

## Rollout

1. Run in **shadow mode** for 4–6 weeks: score PRs, block nothing.
2. Compare flagged PRs with actual reverts and HIL regressions, then tune caps.
3. Turn on enforcement, starting with untrusted agents and the most critical paths.

Success measures: fewer reverts and HIL regressions on agent PRs, and fewer review hours spent on low-risk ones.

---

## Getting started (v0.1: Compliance for Python)

The first working piece is the **Compliance** dimension for Python:

- New lint (ruff), type (mypy `--strict`) and format failures cost points. Failures already present at the base are free.
- Removing, skipping or weakening tests is caught (test integrity).
- Findings are weighed by tier: **defects** in full, **hygiene** and **cosmetic** findings capped, so style noise never outweighs a real bug.
- It **fails closed**: changed code Forge can't score, a tool at the wrong version or a check that can't run is reported as incomplete evidence and goes to review or blocks; it never passes silently.
- Standards and policy come from the **target branch tip**, never from the PR. Check tools never import code from the PR.

See [docs/trust-model.md](docs/trust-model.md) for the guarantees and [docs/roadmap.md](docs/roadmap.md) for what comes next.

**Command line**

```bash
pip install "git+https://github.com/hardikashah-eng/forge"
forge check --base origin/main --head HEAD            # exit 1 when the gate is BLOCK
forge check --base origin/main --fail-on review      # stricter: also fail on REVIEW
forge check --base origin/main --json                # full verdict with fingerprint
forge baseline https://github.com/pallets/flask --count 20 --runs 3   # replay merged PRs
```

**GitHub Actions**

Run the gate from the **target branch** so a PR can't change it: use `pull_request_target`, check out the base branch, fetch the PR head as data, and score it. [`.github/workflows/forge-gate.yml`](.github/workflows/forge-gate.yml) is a complete example. Then make **Forge compliance gate** a required check and require code-owner review for `.github/` and `.forge/`.

The scorecard is posted on the PR as one comment that updates on every push, and written to the job summary.

**MCP server** (any coding agent)

```bash
pip install "forge-pr[mcp] @ git+https://github.com/hardikashah-eng/forge"
forge-mcp      # stdio server with check_compliance and list_standards
```

**Changing the rules for your repo**: add `.forge/standards/python.yaml` and `.forge/policy.yaml` and merge them through review. This repo's own [`.forge/`](.forge) is an example.
