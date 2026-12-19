# Provenance: who wrote the code

Forge shows, for every line a PR adds, whether a person, an agent, or both wrote it, and which agent. It reads attribution that other tools record; it never guesses.

## What Forge reads (built)

| Source | Where | Format |
|---|---|---|
| [Agent Trace](https://agent-trace.dev) records (open spec, v0.1 RFC) | JSON files passed with `--agent-trace`, or JSON notes in `refs/notes/agent-trace` | `files[].conversations[].ranges[]` with a contributor type (`ai`, `human`, `mixed`, `unknown`) and `model_id`; a range can override its conversation's contributor |
| [Git AI](https://usegitai.com) authorship logs | `refs/notes/ai` | v3 text log: attested files, `<prompt hash> <line ranges>`, then JSON metadata naming each prompt's agent |

Line numbers in a record refer to the revision it was recorded at. Forge traces every added line back with `git blame` to the commit and original line that introduced it, so attribution survives later edits that move lines. A record with no revision describes the file as it is at the PR's head. Lines with no record are **unknown**, never assumed human.

```sh
git fetch origin 'refs/notes/*:refs/notes/*'   # notes travel separately from commits
forge score --base origin/main --provenance      # adds a Provenance section
```

MCP: `provenance_report(repo_path, base, head, agent_trace_paths)`.

**Not scored, not in the fingerprint.** Notes are pushed and fetched separately from commits, so the same revisions can arrive with or without them; putting them in the score would break the determinism contract. Provenance is shown for people and fed into the registry work below.

## Signed agent provenance (design, not built)

Today the gate identifies an agent by its GitHub bot account or by a `Forge-Agent:` commit trailer the agent declares. A trailer is a claim anyone can type. The goal is that an agent's PR only gets an onboarded agent's trust if the agent can **prove** it wrote it.

1. **Registry entries pin a signing identity.** Onboarding records, next to the agent and version, the identity its commits are signed with: a Sigstore keyless identity (OIDC issuer and subject, for agents running in CI), or an SSH or GPG key fingerprint for self-hosted agents.
2. **Agents sign their commits** (`gitsign` for Sigstore, or SSH signing) and attach an in-toto attestation of the run: agent and version, model, the task, and a hash of the session trace (agent-tracer, Agent Trace record).
3. **The gate verifies** in the trusted score job: every commit in the PR whose author claims an agent must carry a valid signature from that agent's registered identity, and the attestation's subject must match the commits. Unsigned or mismatched claims are treated as an unknown author: never onboarded, never auto-approved.
4. **Provenance ties in:** lines attributed to an agent in Agent Trace or Git AI must come from commits signed by that agent; otherwise the scorecard flags the mismatch.

Open questions for the owner: which signing methods to accept first (Sigstore keyless is the least key management), and whether human commits must also be signed.
