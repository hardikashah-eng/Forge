# Suppressions set in tool configs

Status: **built**. December 21, 2026. Compliance evidence; roadmap step 8 "Anti-gaming depth".

Nothing here changes a locked spec. The result is evidence shown on the scorecard, never scored, never gated and never in the scorecard's fingerprint.

User docs: [../config-suppressions.md](../config-suppressions.md).

## Problem

Compliance and Security score what linters, type checkers and scanners report. Every one of those tools reads a config file, and a PR can edit it: one line in `pyproject.toml` (`"src/legacy/*" = ["S", "F401"]`), `"strictNullChecks": false` in `tsconfig.json`, `unsafe_code = "allow"` in `Cargo.toml`. The findings then never exist, so nothing downstream sees them disappear. An agent that can't make a check pass has every reason to do this, and the edit sits in a file a reviewer skims.

The inline-markers report (`# noqa`, `NOLINT`, in review separately) names this gap in its limits: "Suppressions set in tool configuration (`per-file-ignores`, `extend-ignore`, an ESLint `overrides` block, a `.clang-tidy` `Checks:` line) aren't listed."

Some of these edits reach Forge itself. Forge runs ruff and mypy in isolated mode and ESLint with its own config, but tsc runs with the project's `tsconfig.json`, cargo clippy reads `Cargo.toml` `[lints]` and `clippy.toml`, and clang-tidy reads `.clang-tidy` `CheckOptions` even though Forge's `-checks` overrides the `Checks` line. A PR that relaxes those changes what Forge's own Compliance run reports for its head.

## Goal

Every setting a PR loosens in the tool configs it changes, listed for a person with the rules it switches off, where it applies, and whether it reaches Forge's own Compliance run, without running anything from the PR and without gating.

## Goals and non-goals

Goals:

- One report covering the configs of the five languages Forge checks: ruff, flake8, pylint, mypy, pyright, Bandit, coverage, ESLint, tsc, clang-tidy, golangci-lint, rustc and clippy.
- Settings compared, not lines: a reformatted or reordered config adds nothing, and a setting moved between files (`.flake8` into `setup.cfg`) is *moved*, not loosened.
- A `reaches` field so the one class that changes Forge's own verdict stands out.
- Read as data only; malformed or JavaScript configs listed, never guessed from or run.
- New modules only: no shared file edited, no code imported from open PRs.

Non-goals:

- Scoring or gating, and any change to a dimension, the fingerprint or the gate. The December 20 proof replay keeps only Compliance and Security gating, and this feature adds nothing that can block or approve a PR.
- Making Forge's own runs immune to these files (e.g. running tsc with a Forge-owned tsconfig). That changes Compliance results and belongs in its own PR with its own evidence.
- Following `extends` (tsconfig, ESLint presets), which would mean resolving packages from `node_modules`.
- Judging whether a loosening is justified.

## Design

1. **Files.** The paths the PR adds, modifies or deletes (`gitutil.changed_files` and `deleted_files`) whose name is a known config file. Unchanged configs are not read: their settings are the same on both sides.
2. **Read.** Each file at the base (merge base by default) and the head with `git show`, at most 1 MB, parsed with `tomllib`, `json` (plus a small JSONC reader that strips comments and trailing commas for `tsconfig.json`, `.eslintrc`, `pyrightconfig.json`), `yaml.safe_load` or `configparser` without interpolation. A parse error on either side drops the whole file into *not read*. `eslint.config.*` and `.eslintrc.js` are listed as *not read* without being opened.
3. **Normalise.** Each parser turns a file into two kinds of record:
   - an **entry** `(tool, kind, setting, scope, rule, on)`: a rule, linter or path the config switches off (`on=False`, e.g. a ruff ignore) or on (`on=True`, e.g. a ruff `select` code, a clang-tidy check, an ESLint `extends` preset). Scopes are repo-relative: a config in `pkg/` scopes to `pkg/**`, a per-file pattern to `pkg/<pattern>`, a mypy section to `module <pattern>`, a tsconfig to its own path;
   - a **value** `(tool, setting, scope) → (shown, rank)` where a higher rank is looser: `line-length`, `fail_under` (negated), an ESLint rule's `error`/`warn`, a Cargo lint's `forbid`/`deny`/`warn`, tsc's effective strict flags, mypy's effective check flags under `strict`.
4. **Compare.** Entries compare as sets keyed without the file path: an off entry only at the head, or an on entry only at the base, is loosened; the reverse is tightened; one present at both in different files is moved. Values compare by rank; a value missing at one revision uses the tool's known default or is skipped. A tsconfig that `extends` another marks the flags it doesn't set as inherited, which are never compared. `CheckOptions` values are listed on any change.
5. **Classify.** `category` is `security` when the tool is a scanner or the rule names a security check (ruff `S…`, gosec `G…`, clang-tidy `cert-…`, ESLint `no-eval`, Rust `unsafe_code`), else `lint`, `type` or `coverage`. `reaches` is `compliance` for the settings Forge's runners read from the tree, `security-sarif` for other security settings, `repo-ci` otherwise.
6. **Show.** `forge config-suppressions` (Markdown, `--json`, `--fail-on none|compliance|security|any`), the MCP tool `config_suppression_report`, and a scorecard section through the `score_extras` hook, appended after the score is computed. The section is empty when nothing loosened and every changed config was read.

### Architecture

```mermaid
flowchart LR
  diff["changed + deleted paths<br/>(git diff base..head)"] --> pick{"known config<br/>file name?"}
  pick -- "eslint.config.js etc." --> notread["not read<br/>(listed)"]
  pick -- yes --> read["git show base:path<br/>git show head:path"]
  read --> parse["parse as data<br/>tomllib / json / yaml / ini"]
  parse -- error --> notread
  parse --> norm["entries (off / on)<br/>values (rank)"]
  norm --> cmp["compare base vs head<br/>by setting, not by file"]
  cmp --> report["Report: loosened, tightened,<br/>moved, not read"]
  report --> cli["forge config-suppressions"]
  report --> mcp["MCP config_suppression_report"]
  report --> card["scorecard section<br/>(score_extras, after scoring)"]
  card -.->|never| gate["gate / fingerprint"]
```

### Files

| File | Role |
|---|---|
| `src/forge/config_suppressions.py` | parsers, comparison, report model, Markdown |
| `src/forge/commands/config_suppressions.py` | `forge config-suppressions`, `--no-config-suppressions`, scorecard section |
| `src/forge/mcp_tools/config_suppressions.py` | MCP tool |
| `tests/test_config_suppressions.py` | tests |
| `docs/config-suppressions.md` | user docs |

All new: discovered through the command and MCP plugin packages, so no shared file changes. The module imports only `forge.gitutil`; nothing in scoring or gating imports it (a test checks this).

## Alternatives considered

- **Extend the inline-suppressions report.** One report would be tidier for reviewers, but it is in an open PR; building on it would stack this PR on that one. Separate modules merge in any order; a follow-up can link the two sections.
- **Reuse the linter-config reader in review for FRG-04 (adopting repo linter configs).** It reads ruff, ESLint, golangci-lint, clippy and clang-tidy configs at the root only, to propose standards. Importing it would stack on that PR, and its records describe one revision rather than a base-to-head difference across nested configs. The parsing overlaps; see trade-offs.
- **Diff the config lines like the inline report does.** Simpler, but reordering, reformatting or moving a setting between files would show as loosening, and value changes (a limit raised, `error` to `warn`) have no line-level meaning.
- **Run each tool to print its resolved config** (`ruff check --show-settings`, `tsc --showConfig`, `clang-tidy --dump-config`). Exact, including `extends`, but it executes tools against the PR's tree (and ESLint's JS configs would run PR code), needs every toolchain present, and is slow. Rejected for a report that should run anywhere in seconds.
- **Gate on `--fail-on compliance` by default.** It would catch real gaming, but only Compliance and Security may gate, this list feeds neither score, and a legitimate config change would block merges with no override path. Left as an opt-in exit code.

## Testing

`tests/test_config_suppressions.py` builds real git repos with base and head commits:

- pyproject: ruff ignore, per-file-ignores, dropped `select` code (security), raised line length; mypy flag off under `strict`, module `ignore_errors`; Bandit skips. Reaches are `repo-ci`/`security-sarif`.
- Unchanged configs aren't read; settings moved between files count as moved; removing ignores tightens.
- setup.cfg flake8 per-file-ignores (multi-line), mypy sections; `.coveragerc` and pyright; nested config scope.
- tsconfig: a strict-family flag off reaches Compliance; `extends` is not guessed; dropping `strict` relaxes the family; `tsconfig.build.json` doesn't reach Compliance; deleting a strict tsconfig relaxes to defaults.
- ESLint: off, `error`→`warn`, overrides scope, dropped `extends` preset; `package.json` `eslintConfig`; a JS config that would throw is never loaded.
- clang-tidy `Checks`, `WarningsAsErrors`, `CheckOptions` (list and mapping forms); golangci-lint v1 and v2; Cargo `[lints]`/`[workspace.lints]` and `clippy.toml`, all reaching Compliance; a lint set only at the head isn't guessed.
- A malformed config is listed as not read; Markdown caps rows and rules.
- CLI `--json` and each `--fail-on`, exit 2 on a bad revision; the scorecard section appears, is suppressible, and returns nothing rather than failing when git fails.
- Nothing in `src/forge` other than the feature's own modules refers to it.

The MCP tool was checked by registering it on an `MCPServer` and calling it. CI's `test_mcp.py` picks it up from `TOOLS`.

## Risks

- **False alarms** from defaults Forge assumes (ruff's 88, mypy's and tsc's flags). Mitigation: defaults only where documented by the tool; everything else is compared only when set at both revisions.
- **Misses** through `extends`, presets, precedence between configs, and settings this reader doesn't know. The report is a reviewer's aid, not a guarantee; the limits are listed in the user docs.
- **Noise on legitimate config work** (a migration that relaxes rules on purpose). It is informational and shows the rules, so a reviewer can confirm quickly.
- **Parser safety.** `yaml.safe_load`, `tomllib`, `json` and `configparser` with interpolation off read untrusted text without running it. Files over 1 MB aren't read.

## Trade-offs and assumptions

- **Assumed:** the repo's runners are as on `main` today: ruff `--isolated`, mypy with an empty config, ESLint with Forge's config, tsc with `-p tsconfig.json`, cargo clippy in the crate, clang-tidy with `-checks=-*,...`. If a runner changes, `_READS_IN_COMPLIANCE` must change with it.
- **Trade-off:** parsing overlaps with the FRG-04 linter-config reader in review. Keeping them separate lets both PRs merge in any order; the cost is two readers for ruff/ESLint/golangci/clippy/clang-tidy configs until a follow-up shares one.
- **Trade-off:** comparing by setting across all changed files means precedence between configs isn't modelled (a `mypy.ini` that shadows `setup.cfg`). Chosen over per-file comparison so moves don't look like loosening.
- **Default chosen:** `--fail-on none`. Reversible per repo; nothing gates by default.
- **Default chosen:** the scorecard section is on, but only appears when there is something to show, matching the other informational sections.
- **Default chosen:** a CheckOptions change is listed whichever direction it goes, since a wrong guess about direction would hide a loosening.
- **Default chosen:** for tsc, only `tsconfig.json` reaches Compliance; `tsconfig.*.json` is reported as `repo-ci`, because Forge runs `tsc -p tsconfig.json`.

## Follow-ups

- Link the inline and config sections on the scorecard once both are on `main`, and share the security-rule classification.
- Share one config reader with the FRG-04 linter-config adoption once it merges.
- Decide whether Forge's own tsc, clippy and clang-tidy runs should stop reading the PR's settings (a Forge-owned tsconfig overlay, `--config` for clippy thresholds, `--config=` for clang-tidy). That changes Compliance and needs its own evidence.
- Follow tsconfig `extends` to a file inside the repo (no package resolution).
- Feed the counts into the outcome labels so the proof replay can test whether config loosening predicts reverts, before any score uses it.
- Add a row for `config_suppression_report` to the README's MCP tool list in a small docs PR.
