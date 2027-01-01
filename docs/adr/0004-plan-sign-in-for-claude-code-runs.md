# 4. Claude Code benchmark runs may use the owner's Claude plan sign-in

Date: 2026-12-31. Status: proposed.

## Context

`forge agent compare` ran claude-code only with `ANTHROPIC_API_KEY`, billed per token and
capped by `--provider-cap` dollars per trial. Owners who already pay for a Claude plan asked
why a comparison needs extra API spend. Claude Code accepts `CLAUDE_CODE_OAUTH_TOKEN` from
`claude setup-token`, which draws on the plan's usage limits instead of a bill. Harbor 0.31
supports it through `CLAUDE_FORCE_OAUTH`.

## Decision

Add `--claude-auth plan` for claude-code only. A plan run:

1. passes only `CLAUDE_CODE_OAUTH_TOKEN` and `CLAUDE_FORCE_OAUTH=1` to Harbor, never the
   API key, because Claude Code prefers the key when both are present;
2. requires `--plan-runs`, a cap on trials started, kept in `plan-ledger.json` across
   resumes, with an optional `--plan-tokens` cap on reported tokens;
3. treats Claude Code's plan-limit messages as a pause, not an agent failure: the attempt
   is parked, later plan trials wait, and the report is marked partial until `--resume`
   finishes them;
4. reports no billed dollars, keeping Harbor's estimate as reported data;
5. scrubs the token from everything Forge keeps and refuses to grade a workspace that held
   it.

## Consequences

- Plan results and API-key results are not priced the same way. A report never mixes a
  plan agent's missing dollars into cost per approved task.
- Detection of plan limits depends on Claude Code's current wording. A changed message
  becomes an incomplete trial, which is the behaviour before this change, not a silent pass.
- Harder to reverse: report.json gains `auth`, `plan_tokens`, `paused`, `partial` and
  `finished_tasks`, and trial rows gain `paused` and `redacted_files`. Readers of old
  reports are unaffected, but anyone consuming the new fields depends on them.
- The token is broader than an API key: it acts on the owner's whole plan for a year. Forge
  never stores it, but the agent can read it inside its container. Use a token made for
  this purpose and keep the output directory private.
- Use stays with Anthropic's terms for the owner's plan: own token, own machine, own
  evaluation. Forge offers no Claude sign-in and never collects or relays one.
- Codex (ChatGPT sign-in through `~/.codex/auth.json`) and Gemini CLI (Google sign-in
  through `~/.gemini/oauth_creds.json`) have similar Harbor switches. They copy credential
  files rather than one variable, and Gemini's sign-in needs other hosts on the allowlist,
  so they are left for a separate decision.
