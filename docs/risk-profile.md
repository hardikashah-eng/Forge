# Drafting the risk profile

Risk weighs every change by how critical the code it touches is. That criticality comes from `.forge/risk-profile.yaml` on the default branch, and it is **reviewed by a person**: Forge never decides on its own what's safety-critical. Without a reviewed profile, every path gets the default criticality and Risk says it isn't enforced.

Forge can draft the profile from the repository's own history, so the review starts from evidence instead of a blank page.

```sh
forge scan-repo                    # the riskiest-looking files, with their evidence
forge propose-profile              # writes .forge/risk-profile.proposed.yaml
```

MCP: `scan_repo`, `propose_profile`. Both are deterministic: they read the tree at `--rev` (default `HEAD`) and the history before it, with "now" fixed to that commit's time.

## What it measures

For every code file at the revision (tests, docs, examples, vendored and generated code are left out):

| Signal | Meaning | Counts in full at |
|---|---|---|
| Bug fixes | commits in the window (default 365 days) whose subject says fix, bug, hotfix, regression or revert | 8 |
| Recent churn | commits in the last 90 days | 10 |
| Used by | other files that mention the file's name | 30 |
| Sensitive name | the path mentions auth, secrets, crypto, payments, migrations, safety, control, release… | yes / no |
| Owned | CODEOWNERS covers it | yes / no |

It also notes whether any test names the file, as context for the reviewer (not in the score).

## How the proposal scores

```text
file score = 0.1 + 0.9 × (0.35 bug fixes + 0.20 churn + 0.20 used by + 0.15 sensitive + 0.10 owned)
```

Each signal is its value divided by its full-count anchor, capped at 1; the result is rounded to 0.1. Files are grouped into **areas** (two directory levels, not counting a leading `src/` or `lib/`). Each area gets the median of its files' scores, and a file that differs from its area by 0.2 or more gets its own rule (up to 40, most different first). Every rule carries its evidence (`reason`), a `confidence` (high: 20+ commits, medium: 5+, low: fewer) and `status: proposed`.

These weights are a starting point for the review, not a locked formula: nothing scores a PR from them until a person saves the reviewed file.

## Reviewing it

1. Start with `confidence: low` rules: there's too little history to trust them.
2. Raise anything the history can't see: a rarely changed but safety-critical module, a new payment path. Lower generated or throwaway code.
3. Add `reviewed_by:` to the rules you checked, remove the `status` lines, and save the file as `.forge/risk-profile.yaml` in a PR. `forge propose-profile` refuses to write that file itself.

Every `score` and the `default` must be a number from 0 to 1. A profile with anything else (`.nan`, `.inf`, a negative number, a value above 1, text) is refused when it is read: Risk, Breaks and every custom dimension that reads criticality fail closed (the policy's `on_check_error`) and name the rule to fix.

Re-run it after big changes; comparing two proposals shows where risk moved.

## Standards from the repo's linter configs

Alongside the risk profile, `forge propose-standards` (MCP `propose_standards`) drafts each language's `.forge/standards/<language>.proposed.yaml` from the repo's own ruff, ESLint, golangci-lint, clippy and clang-tidy configs, so Forge doesn't flag what the repo's linter deliberately allows. Each adopted setting names its source file, and anything that would switch off a defect-tier check is left for the reviewer. See [linter-configs.md](linter-configs.md).
