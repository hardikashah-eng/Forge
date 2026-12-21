# Agent commits: which commits in a PR an agent made

The gate checks the PR's **author** against the agent registry. A PR opened by a person can still carry commits an agent made: Copilot pushing fix commits to someone's branch, a coding agent asked to address review comments, an assistant named as co-author. `forge agent-commits` lists every commit in the PR with who made it and the evidence for that, and, with `--rescore`, what each agent commit did to Compliance.

Shown, never scored or gated, and not in the scorecard's fingerprint.

```sh
forge agent-commits --base origin/main                 # one row per commit
forge agent-commits --base origin/main --rescore       # plus Compliance after each agent commit
forge agent-commits --base origin/main --json          # the report as JSON
forge score --base origin/main --agent-commits         # the same table on the scorecard
```

MCP: `agent_commits(repo_path, base, head, rescore, max_scores, identities_path)`.

## Kinds

| Kind | When |
|---|---|
| `agent` | The commit's author is a known agent identity, or the commit declares one with a `Forge-Agent:` trailer |
| `mixed` | A person's commit (or a commit an agent committed for a person) with an agent `Co-authored-by:` trailer, or with agent-written lines on record (Agent Trace or Git AI) |
| `bot` | An automation account (`…[bot]`) that isn't a known agent, e.g. Dependabot |
| `unknown` | No agent evidence. Never assumed human: an agent running under a person's git identity leaves none |

Every row says which evidence it rests on: author, committer, co-author trailer, Forge-Agent trailer or line record.

## Where the evidence comes from

- **Commit identity.** Author and committer, matched against a built-in table of identities that coding agents commit or co-author under (GitHub Copilot, Claude, Devin, Cursor, Jules, Aider) and the repo's own table. Patterns are case-insensitive; `*` is the only wildcard and `[bot]` is literal.
- **Trailers.** `Co-authored-by: Name <email>` naming an agent identity, and `Forge-Agent: <name>`, the trailer agents declare (git reads trailers only from the commit message's last paragraph).
- **Line records.** Agent Trace records and Git AI notes recorded at the commit, the same sources as [provenance](provenance.md). Fetch notes first: `git fetch origin 'refs/notes/*:refs/notes/*'`.

### Your own agents

Add identities in `.forge/agent-identities.yaml` and merge it through review:

```yaml
agents:
  - agent: build-bot
    emails: ["build-*@corp.example"]
  - agent: internal-coder
    names: ["coder[bot]"]
```

Forge reads this file from the **target branch** (or `--policy-ref`), never from the PR, so a PR can't delete the entry that names its own agent. `--agent-identities FILE` overrides it for a local run.

### Registry lookup

`--agent-registry <checkout>` looks up each agent commit's account in the [agent registry](agents.md): a `[bot]` user name, or the login in a GitHub noreply address (`<id>+<login>@users.noreply.github.com`). The table then says *onboarded* or *not onboarded*. This is shown, not enforced: the gate still checks the PR author only (see [Limits](#limits)).

## Re-scoring Compliance after each agent commit

With `--rescore`, Forge scores Compliance at each agent or mixed commit and at its first parent, both against the PR's base and with the policy and standards of the target branch. The table shows the gate and score before and after, and the findings Compliance lists (defects and test bypass) that the commit added. A ⚠️ marks a commit after which the gate got worse.

- Each revision is scored once; `--max-scores` (default 20) caps how many. Commits past the cap are listed as *not re-scored*, never guessed.
- A first parent outside the PR (an older commit merged in) is not compared.
- Only Compliance: Security's SARIF evidence comes from CI for the head commit, and its line numbers don't hold at an earlier commit. The head's Security result is on the scorecard as always.
- Re-scoring runs the pinned check tools once per revision. It runs no PR code, but it takes a few seconds per revision.

## Limits

- **Claims, not proof.** Commit identities and trailers are whatever the pusher typed. An agent can commit under a person's name and leave no trace, and a person can claim to be an agent. Signed agent provenance ([provenance.md](provenance.md#signed-agent-provenance-design-not-built)) is what would make this proof.
- **The built-in table is a starting set.** Vendors change how their agents commit. If an agent shows up as `unknown`, add it to `.forge/agent-identities.yaml`.
- **Not in the gate.** The registry check doesn't yet cover agents that made commits in someone else's PR. Whether it should is an owner decision (it would block PRs today's gate passes).
