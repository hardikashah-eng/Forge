# forge doctor: check a repository's Forge setup

Status: implemented in `src/forge/doctor.py`, `src/forge/doctor_github.py` and `src/forge/commands/doctor.py`. User guide: [docs/doctor.md](../doctor.md).

## Problem

Forge's guarantees depend on how a repository wires it up, and most of that wiring lives outside Forge's code: a workflow that runs from the default branch, a policy on that branch, actions pinned by commit, least-privilege tokens, CODEOWNERS on the gate, scanners whose SARIF the gate reads, and `Forge compliance gate` as a required check. Each of these is a sentence in a comment or a doc today (`forge-gate.yml`'s header, [evidence.md](../evidence.md), [security-checks.md](../security-checks.md)). A repository can miss any one of them and the gate still posts green scorecards; the gap shows only when a PR that should have been held merges.

Running the new command on Forge's own `main` found three such gaps: 14 actions in `forge-gate.yml` are pinned to tags, the gate reads no scanner SARIF (Security is *not measured*), and `main` has no required status checks at all.

## Goal

One read-only command that tells an adopter, in a minute, which setup steps are missing and exactly how to fix each, without changing anything and without becoming part of any verdict.

### Goals

- Read everything from the trusted revision (the default branch), the same place the gate runs from.
- Each finding has an id, a status (`ok`, `info`, `warn`, `fail`, `skip`) and a concrete fix.
- Work offline; use the network only for required checks, only when asked (`--repository` plus a token), and say *skip* when it can't read them.
- Markdown for people, JSON for tools; exit 0 unless `--strict`.

### Non-goals

- Fixing anything (no writes, no API calls that change settings).
- Gating a PR, or feeding the scorecard, the fingerprint or any dimension.
- Proving the gate is safe; it catches the common mistakes, the trust model covers the rest.
- GitLab and Bitbucket pipeline linting (recognised, not checked; follow-up).

## Design

```mermaid
flowchart LR
  A[forge doctor] --> R[resolve rev: origin/HEAD or --rev]
  R --> F[git show / ls-tree at rev]
  F --> P[policy: present, loads, mode]
  F --> W[workflows: find the gate by forge score/post or Forge's action]
  W --> T[trigger: workflow_run, upstream name exists]
  W --> N[pins: every uses: at a 40-hex SHA]
  W --> M[permissions: top-level set, no wide writes, id-token scoped]
  W --> C[checkout: persist-credentials false]
  F --> S[SARIF: gate passes --sarif; who produces SARIF]
  F --> O[CODEOWNERS covers gate workflows and policy]
  A -. optional, read-only .-> G[GitHub: branch protection + rulesets]
  G --> Q[required check: Forge compliance gate]
  P & T & N & M & C & S & O & Q --> OUT[Markdown or JSON, exit 0]
```

- **Command module** `commands/doctor.py` uses the `add_parsers`/`run` hooks, so `cli.py` isn't edited (CONTRIBUTING).
- **Checks** in `doctor.py` are small functions returning `list[Check]`; per-workflow checks are a tuple so adding one is one line. Workflow files are parsed with `yaml.safe_load`; the bare `on:` key (read by PyYAML as `True`) is handled. Pins are found line by line so each finding carries its line number.
- **Gate detection** is by content (`forge score`/`forge post`, or a `uses:` of an action named `forge`), not by file name, so a renamed gate is still found.
- **Required checks** (`doctor_github.py`) union classic branch protection (`GET /branches/{b}`: `contexts` and `checks`) and rulesets (`GET /rules/branches/{b}`), both readable with a read token. HTTP and network errors become a *skip* with the reason, never an *ok*.
- **Imports**: `doctor` → `doctor_github` → `http`; `doctor` → `codeowners`, `globs`, `gitutil`, `policy`, `github` (for `STATUS_CONTEXT`). Nothing imports `doctor`, so there is no cycle.

## Alternatives considered

- **A new gate finding** (e.g. block when the gate is unpinned). Rejected: setup is a property of the repository, not of a PR, and the Dec 20 proof replay is a reason to add no new gating; only Compliance and Security gate.
- **Use `actionlint`/`zizmor`.** They are stronger general linters but are new dependencies, and they don't know Forge's specifics (policy loading, the `Forge compliance gate` context, the SARIF hand-off). Doctor's fixes point to the same practice; running those tools alongside is fine.
- **Read the working tree.** Rejected: it would report edits that aren't on the default branch, which isn't what the gate runs.
- **An MCP tool now.** Deferred: the README's tool table is shared and in flux across open PRs; a follow-up adds `forge_doctor` with its row.
- **`fail` for unpinned actions.** Kept at `warn`: tag pins are common, and `fail` is reserved for gaps that let a held PR merge or let a PR edit its own gate.

## Testing

`tests/test_doctor.py` builds throwaway git repos and checks: a good setup has no warnings; a bad gate (`on: pull_request`, tag pins, workflow-wide `contents: write` and `id-token: write`, token-keeping checkout, no SARIF, no CODEOWNERS) gets a finding with a fix for each; no gate fails; a missing top-level `permissions` fails; a `workflow_run` naming a missing workflow fails; a policy that doesn't load fails and shadow mode is info; the working tree is ignored in favour of the revision; SARIF produced elsewhere is named; classic and ruleset contexts are both read; API errors become messages; GitLab gates are recognised; the CLI exits 0, 1 only with `--strict`, 2 on a bad revision, and `--json` parses. Also run by hand on Forge's own repo (see Problem).

## Risks

- **False confidence.** An all-`ok` run doesn't mean the gate is safe. Mitigated by the doc's *What it doesn't do* and by naming the trust model.
- **Content-based gate detection** can count a workflow that only mentions `forge score` in a comment, or miss a gate that calls Forge through a wrapper script. Both show up plainly in the output (`gate.workflow` lists the paths).
- **Hidden protection.** Some tokens see `protected: false` for settings they can't read. A `fail` for `required.check` should be confirmed in the repository settings before acting on it.

## Trade-offs and assumptions

- **Default revision is `origin/HEAD`, else the checkout** (safer: matches where the gate runs; reversible with `--rev`).
- **Exit 0 by default** (never gated; `--strict` for a scheduled job that wants a signal).
- **No network unless `--repository` and a token are given**, and only GETs.
- **Unpinned actions warn rather than fail**; missing top-level `permissions`, a `pull_request` gate, a missing upstream workflow, a policy that doesn't load and a non-required gate check fail.
- **Assumes GitHub's status context is `Forge compliance gate`** (`github.STATUS_CONTEXT`); a repository that renamed it will see a `fail`.
- **CODEOWNERS coverage** uses Forge's existing glob conversion; it doesn't model last-match-wins or owner-less override lines.

## Follow-ups

- `forge_doctor` MCP tool and a README row, once the open README edits settle.
- GitLab and Bitbucket: pipeline triggers, image pins, protected-branch and merge-check settings via their APIs.
- Check that the gate's tests job uses `--sandbox-user` and that the score job fetches the PR head as data only.
- Optional `--fix` that prints (not applies) a patch for pins and `persist-credentials`.
- Run doctor on a weekly schedule in Forge's own repo once the three gaps it found on `main` are fixed.
