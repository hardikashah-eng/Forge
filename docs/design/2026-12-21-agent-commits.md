# Per-commit agent attribution and Compliance after each agent commit

Status: **built** (backlog FRG-25, P1, proposed; roadmap step 6 "Provenance"; February slice "Provenance and validation"). December 21, 2026.

Nothing here changes a locked spec, the score, the gate or the fingerprint. The result is evidence on the scorecard and in a command.

User docs: [../agent-commits.md](../agent-commits.md).

## Problem

Forge decides whether an agent may merge by looking at one account: the PR's author. Agents increasingly work inside PRs they didn't open. GitHub's Copilot coding agent pushes fix commits to a person's branch; Claude Code, Cursor and Aider add themselves as co-authors; a person asks an agent to address review comments and pushes the result. In all these cases the registry check sees a person, and the reviewer sees one scorecard for the whole PR with no way to tell which commit, made by whom, introduced a finding.

Line provenance (FRG-07, on `main`) answers "who wrote each added line" from Agent Trace and Git AI records, but only where those tools are installed, and not per commit.

## The backlog item and the goal it serves

FRG-25 (P1, proposed, depends on FRG-07 which is done): *"Per-commit agent attribution; re-score after each agent fix commit, such as Copilot Agent Merge."* Verification: a fixture PR with human and Copilot commits gives the same per-commit authors in 3 runs. Validation: on 10 real mixed PRs the scorecard names which commits each agent wrote, and a reviewer agrees.

It serves the evidence goal: a reviewer, an auditor or a later registry rule can see which agent made which commit and what that commit did to the gating Compliance dimension.

## Goals and non-goals

Goals:

- Every commit in `base..head` gets a kind (`agent`, `mixed`, `bot`, `unknown`), the agents named, and the evidence for it.
- Deterministic: the same commits (and notes) give byte-identical JSON.
- Re-score **Compliance** (a gating dimension) after each agent commit and its parent, and list the findings that commit added.
- The repo can name its own agents, from the target branch only.
- Optional registry lookup per agent account, shown only.

Non-goals:

- No change to the gate, the score or the fingerprint. In particular the registry check stays on the PR author (see [Follow-ups](#follow-ups)).
- No re-scoring of the other dimensions. The Dec 20 proof replay found none of the eight scores beat flagging the largest PRs; the draft policy keeps only Compliance and Security gating, so a per-commit view of the informational ones would suggest a precision they don't have.
- No Security re-score: its SARIF comes from CI for the head commit only.
- No network calls (no GitHub API for commit authors or PR timelines), no new dependencies.
- No proof of identity: that is signed provenance, designed in docs/provenance.md and not built.

## Design

`forge.agent_commits`:

1. `classify(repo, base, head, identities, sources, registry_root)` reads `git log --reverse --topo-order` over `merge-base..head` with author, committer, subject and git's own trailer parsing (`%(trailers:only,unfold)`). For each commit it collects signals:
   - author / committer matching an identity (repo table first, then `KNOWN_AGENTS`);
   - `Co-authored-by:` naming an agent identity; `Forge-Agent:` declaring one;
   - Agent Trace / Git AI spans of kind `ai` or `mixed` recorded at that commit (`provenance.load_notes`).
   Kind: `agent` if the author or a `Forge-Agent:` trailer names an agent; else `mixed` if any signal; else `bot` for a `[bot]` account; else `unknown`.
2. `rescore(repo, report, target, max_scores)` scores Compliance (`scorecard.score(..., only=["compliance"], use_merge_base=False)`) at each agent or mixed commit and its first parent, base fixed at the merge base, policy from `target`. Results are cached per revision; the cap counts revisions; commits over it are skipped with a reason. New findings are the Compliance items (defects, test bypass) at the commit that weren't at its parent, compared by path and message (line numbers move between revisions).
3. `markdown(report)` renders a collapsed scorecard section; `Report` dumps to JSON.

Wiring follows CONTRIBUTING.md: `commands/agent_commits.py` (the `agent-commits` subcommand and `forge score --agent-commits` through `score_extras`) and `mcp_tools/agent_commits.py` (`agent_commits`). No shared file changes besides README step 6 and the MCP table row.

```mermaid
flowchart LR
    log["git log base..head<br/>author, committer, trailers"] --> classify
    notes["refs/notes/ai, refs/notes/agent-trace<br/>(forge.provenance)"] --> classify
    ids[".forge/agent-identities.yaml<br/>on the target branch"] --> classify
    known["KNOWN_AGENTS"] --> classify
    classify --> report["Report: kind, agents, evidence per commit"]
    registry["agent registry checkout (optional)"] -. "onboarded?" .-> report
    report --> rescore["rescore: Compliance at each agent commit and its parent"]
    rescore --> report
    report --> md["scorecard section (not scored)"]
    report --> json["--json / MCP agent_commits"]
```

## Alternatives considered

- **Ask the GitHub API who authored each commit.** It maps emails to accounts and knows the Copilot coding agent's sessions, but needs network and a token in the score job, and would make the result depend on API state. Git already holds the identities and trailers; the API can be a later adapter.
- **Re-score every dimension per commit.** Rejected: only Compliance and Security gate under the draft policy, and the others didn't beat PR size in the proof replay.
- **Fold commit agents into the registry check now.** It would close the "person opens the PR, agent makes the commits" gap, but it changes what the gate blocks, on evidence (commit identity) that is a typed claim. Left as an owner decision.
- **Treat commits with no agent evidence as human.** Rejected for the same reason provenance doesn't: an agent running under a person's git identity leaves no trace.

## Testing

`tests/test_agent_commits.py`:

- A fixture PR with a plain commit, a Copilot-authored commit, a Claude co-authored commit, a Dependabot commit, a `Forge-Agent:` commit and an Agent Trace–recorded commit: each gets the expected kind, agents, logins and evidence; counts add up.
- Three runs give byte-identical JSON (the backlog's verification).
- `[bot]` in a pattern is literal; plain people match nothing.
- Repo identities come from the target branch; the PR's own copy isn't used. Bad identity files are refused, and the CLI exits 2 on one.
- Registry lookup: a registered but not onboarded Copilot account shows *not onboarded*; an agent with no account is reported as a problem.
- Re-score with a stubbed scorecard: new findings per commit, gates before and after, each revision scored once, the cap respected and reported, a first commit compared with the base.
- Re-score with real Compliance (skipped where the pinned tools aren't installed): an agent commit that adds `eval` lists S307 as new.
- CLI: `forge agent-commits` (Markdown and JSON) and `forge score --agent-commits`, with the fingerprint unchanged.

## Risks

- **False confidence from identities.** A row that says `unknown` may hide an agent; a row that says `agent` may be a person typing an agent's address. The section says so in its footer, and nothing gates on it.
- **Stale built-in table.** Vendors change commit identities. The table is small and documented as a starting set; repos extend it.
- **Re-score cost.** Each revision runs the pinned check tools (seconds each). It is opt-in and capped at 20 revisions by default.
- **Findings matched by message.** Two identical messages in one file count once. The comparison is shown as a guide, not a count the gate uses.

## Trade-offs and assumptions

- **Shown, not gated.** Trade-off: the registry gap stays open until the owner decides; in exchange, today's gate behaviour doesn't change on unverified evidence.
- **Only Compliance is re-scored.** Assumes the Dec 20 draft policy (Compliance and Security gate). Security is left out because its evidence is per head; that means a security finding can't be traced to the agent commit that introduced it yet.
- **Assumption: the vendor identities in `KNOWN_AGENTS` are the ones these agents use today** (GitHub noreply addresses for Copilot, Claude, Devin and Jules; `noreply@anthropic.com` for Claude Code co-authors; `cursoragent@cursor.com`; `noreply@aider.chat` and the `(aider)` name suffix). They were not re-checked against vendor docs in this change (no network); a wrong entry only mislabels a row.
- **Assumption: git's trailer parser is the right one.** Trailers outside the last paragraph are ignored, as CONTRIBUTING.md already says for `Forge-Test-Change:`.
- **Linear history assumed for re-scoring.** Merge commits are compared with their first parent; a first parent outside the PR is skipped, not guessed.
- **Registry lookup derives accounts from email and name.** A noreply address names a login; other addresses name none, so a self-hosted agent needs `[bot]`-style names or a registry follow-up.

## Follow-ups

- Owner decision: should the registry check (and its risk budget) apply to every agent that made a commit in the PR, not only the author? If yes, a small PR in `platform_post.agent_gate` reading this report.
- A GitHub adapter (network, in the score job only) mapping commit emails to accounts and reading Copilot coding-agent sessions.
- Per-commit Security once CI can produce SARIF per commit, or a SARIF line remap through `git blame`.
- Signed agent provenance (docs/provenance.md) so identities become proof.
- Validation from the backlog: run on 10 real mixed PRs and have a reviewer confirm the rows.
