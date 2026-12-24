# Suppressions a PR adds

Status: **built**. December 21, 2026. Not a backlog row: a gap in the two scores that still gate (Compliance and Security), found while choosing the day's build. Roadmap step 8 "Anti-gaming depth", with evidence for step 5 "Evidence adapters".

Nothing here changes a locked spec. The result is evidence shown on the scorecard, never scored, never gated and never in the scorecard's fingerprint.

User docs: [../suppressions.md](../suppressions.md).

## Problem

After the December 20 proof replay, the draft policy keeps only **Compliance** and **Security** gating ([demotion.md](../demotion.md)). Both read what tools report:

- Compliance runs ruff, mypy, ESLint, tsc, `go vet`, clippy and clang-tidy on the changed files and scores the findings the PR introduces.
- Security reads SARIF from Semgrep, CodeQL, osv-scanner, Trivy and others, and scores the findings on added lines.

Every one of those tools honours inline suppressions. `subprocess.run(cmd, shell=True)  # noqa: S602` makes ruff's Bandit rule silent, `# nosemgrep` does the same for Semgrep, `# type: ignore` for mypy, `// eslint-disable-next-line` for ESLint, `NOLINT` for clang-tidy. Forge runs these tools with their defaults, so the suppressions work there too (the Python runner calls `ruff check` without `--ignore-noqa`). A PR that adds a suppression therefore removes its own finding from both gating scores, and nothing on the scorecard says so. Coding agents do this routinely when a check fails.

Test integrity already catches the test-side version of this shortcut (skips, removed tests, trivial assertions). The lint, type and scanner side had no check. [trust-model.md](../trust-model.md) doesn't list it as a shortcut.

## Item and goal

| | |
|---|---|
| Item | Suppression report: every inline suppression and scanner-ignore entry a PR adds, shown on the scorecard |
| Why this item | The backlog items that remain open either need the network (FRG-09), assume the scores demoted on December 20 gate merges (FRG-11, 12, 15, 16, 22), depend on unmerged work (FRG-06c to 06i, 08, 18, 21, 24) or need an install (FRG-26). This one strengthens the two scores that still gate and stands alone. |
| Verification | Each marker in a parametrised table is found with its scope, codes and reason; strings and docs aren't counted; moved suppressions aren't new; the score's fingerprint is identical with and without the section |
| Validation | On a real agent PR that adds `# noqa: S603` to silence Bandit, the scorecard shows it as a security suppression with its reason or "none given" (to run on the owner's repos once merged) |

## Goals and non-goals

Goals:

- List every suppression a PR adds, in Python, JavaScript/TypeScript, Go, Rust and C/C++, plus scanner markers valid in any code file and entries added to scanner ignore files.
- For each: where, which tool, what it hides (category), how far it reaches (scope), which rules (or *blanket*), and the reason written beside it.
- Count only what is new: moving or rewriting a line that already had the same suppression isn't new.
- Deterministic and cheap: git reads only, no tool runs, no network, no new dependency.
- On the scorecard without a workflow change; easy to switch off.

Non-goals:

- Scoring or gating. Doing either changes Compliance or Security, which needs a new locked spec version and proof that it helps.
- Judging whether a reason is good.
- Suppressions in tool configuration files (`per-file-ignores`, `.clang-tidy`). Forge's Compliance runs the reviewed standards' configuration, not the repo's.

## Design

```mermaid
flowchart LR
    G[git: changed and deleted files] --> R[read base and head blobs<br/>skip binary or over 1 MB]
    R --> S[scan each file<br/>comments: tokenize for Python,<br/>quote-aware scan elsewhere]
    S --> M[markers: regex table<br/>id, tool, category, scope, codes]
    M --> C[compare multisets of marker + codes<br/>base vs head over all files]
    D[git diff -U0: added lines] --> C
    C --> A[added: new ones on added lines<br/>moved, removed counts]
    A --> O1[forge suppressions<br/>Markdown or JSON, --fail-on]
    A --> O2[forge score section<br/>only when something is added]
    A --> O3[MCP suppression_report]
```

1. **Files.** Changed and deleted files between the merge base and the head. Each file's text at both revisions comes from `git cat-file`; nothing is checked out or run.
2. **Comments.** A marker counts only inside a comment, so a string like `"# noqa"` and Markdown documentation don't count. Python comments come from the standard `tokenize` module (exact, triple-quoted strings included); if a file doesn't tokenize, a line scan takes over. Other languages use a quote-aware scan for the first `//`, `/*` or `#`. Rust attributes and C `#pragma` lines are directives and are matched outside comments.
3. **Markers.** One table (`forge.suppressions.MARKERS`) of regexes with tool, category, scope and whether the marker can name rules. Two markers on one line each keep their own codes and reason (the reason runs to the next marker).
4. **New or not.** For each (marker, sorted codes) key: new = head count − base count over all changed files. Hits on added lines are assigned in path and line order; the first *new* ones are *added*, the rest *moved*. Keys with fewer at head add to *removed*.
5. **Category.** The marker's own category, raised to `security` when a lint marker names a security rule (`S…` for ruff's Bandit rules, `B…` and `G…` for Bandit and gosec, `gosec`, `security`, clang-tidy `cert-…`, Rust `unsafe_…`).
6. **Outputs.** `forge suppressions` (a command module), the `forge score` section via the `score_extras` hook (no change to `cli.py`), and the MCP tool `suppression_report` (a tool module). The report has a schema version (`forge.suppressions/v0`) and a SHA-256 fingerprint of its content.

No shared file changes: a new module in `src/forge/`, one in `commands/`, one in `mcp_tools/`, a new test file and new docs.

## Alternatives

| Option | Why not now |
|---|---|
| Run the tools with suppressions off (`ruff --ignore-noqa`, `eslint --no-inline-config`, clang-tidy has no switch) and score everything | Changes Compliance's results for every repo, so it needs `compliance.v3` and a proof run. Mixed coverage across tools. Kept as a follow-up once the report shows how often agents suppress. |
| Count suppressions as a Compliance finding kind | Same: a locked-spec change, and it would gate on something the proof hasn't tested. |
| A custom dimension collector (`pattern`) per repo | Each repo would write its own regexes, without comment detection or the moved/new comparison. |
| Count all suppressions on added lines | Rewriting a line that already had `# noqa: E501` would look new; noisy on refactors. |
| Opt-in section (`--suppressions`) | Nobody would see it until the gate workflow changes, which needs owner review. The section only appears when something is added, never moves the score, and `--no-suppressions` removes it. |

## Testing

`tests/test_suppressions.py`:

- a parametrised table of 34 markers across Python, TypeScript, JavaScript, Go, Rust, C, C++, Java, Terraform, Docker and YAML: marker, scope, codes, reason;
- strings, Go raw strings, Markdown and Rust lifetimes aren't mistaken for comments;
- two markers on one line keep separate reasons; a Python file that doesn't tokenize is still scanned;
- `collect` on real git history: rewritten and moved suppressions aren't new; new ones in Python, TypeScript and `.semgrepignore` are; a lint marker naming `S603` is security; removals and a binary file are reported; the fingerprint is stable;
- the Markdown table orders security first and caps at 25 rows; formatter markers alone give no section;
- `forge suppressions` JSON, Markdown, `--fail-on` and a bad ref;
- `forge score`: the section appears in `--markdown-out`, the fingerprint is identical with `--no-suppressions`, and the flag removes the section;
- the MCP tool registers its declared name and returns the report.

## Risks

- **Noise.** Repos that use `# noqa` and `# type: ignore` widely will see the section on many PRs, Forge's own included. It lists what a reviewer should look at anyway; `--no-suppressions` turns it off.
- **Heuristic comments outside Python.** A marker in a multi-line string or in the middle of a block comment can be missed or counted. Tree-sitter grammars are already loaded for other checks and could replace the scan later.
- **Missed markers.** The table covers the common tools; a repo's own tool may use another marker. The table is one place to extend.
- **Scope is per marker, not computed.** `# pragma: no cover` is shown as *block* even on a single statement.

## Trade-offs and assumptions

- **Default on, shown only when something is added.** Reversible with one flag, and it reaches the gate's scorecard without a workflow change. Assumes reviewers prefer one more section to a silent gap.
- **Not scored or gated.** Keeps every locked spec and the December 20 policy intact; the cost is that an agent can still suppress and pass. `--fail-on` lets a repo make it binding as its own check.
- **Counting by (marker, codes) over all files.** Assumes moving a suppression with the same codes is not a new decision. A PR that removes `# noqa: E501` in one place and adds it elsewhere shows nothing.
- **Ignore files count every added entry**, structured or not (`osv-scanner.toml`), so a few structural lines (`[[IgnoredVulns]]`) appear as entries. Erring towards showing.
- **Formatter markers are counted, not listed.** `# fmt: skip` and `prettier-ignore` hide layout only. On `main`, the last three commits added 42 suppressions and all 42 were formatter markers, so listing them would bury the ones that matter. They stay in the JSON and the summary.
- **Reasons are shown, not judged.**

## Follow-ups

1. Add the row "Silencing checks" to the anti-gaming table in [trust-model.md](../trust-model.md) (left out here because open PRs #52 and #58 edit that file).
2. A column in `forge replay` rows (security suppressions added) so the proof can test whether they predict reverts or fix-forwards; only then propose `compliance.v3` or `security.v2` scoring them.
3. Auto-approval: refuse a PR that adds a security or blanket suppression (a change to `autoapprove.py`, in its own PR).
4. Run Compliance's tools with suppressions honoured *and* ignored, and show the findings a suppression hid.
5. Configuration-level suppressions: diff the repo's `per-file-ignores`, `.clang-tidy` and ESLint overrides.
6. Tree-sitter comment detection for the other languages.
