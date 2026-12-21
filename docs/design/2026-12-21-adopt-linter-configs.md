# Adopt each repo's existing linter config when proposing standards

Status: **built** (backlog FRG-04, P1, January slice "Risk profiles and anti-gaming"; depends on FRG-03, merged as `scan-repo`/`propose-profile`). December 21, 2026.

Nothing here changes a locked spec. Complexity and naming thresholds stay as `spec/scoring` fixes them; the change is in what a repo's reviewed standards can say and in a new command that drafts them.

User docs: [../linter-configs.md](../linter-configs.md).

## Problem

Forge runs ruff, ESLint, go vet, clippy and clang-tidy in isolated mode with its own standards as the only configuration. That keeps verdicts reproducible, but it means Forge ignores choices the repository made on purpose. The baseline run showed the cost ([baseline/README.md](../baseline/README.md)): a typing update in rich had 114 long lines by Forge's default limit, and the baseline's own conclusion is that `propose_standards` must start from each repo's existing ruff and mypy configuration. A project that allows 120-character lines, or switches off a rule for its tests, gets findings its own CI never raises, and a reviewer learns to skip Forge's lint section. False findings from config mismatch are noise that trains people to ignore the gate.

## The backlog item and the goal it serves

| | |
|---|---|
| Item | FRG-04 "Adopt each repo's existing linter config when proposing standards" (P1, ~2 days) |
| Depends on | FRG-03 repository risk profiling (`scan-repo`, `propose-profile`, merged) |
| Verification | Fixtures for ruff, ESLint, golangci-lint, clippy and clang-tidy configs |
| Validation | No false findings from config mismatch on the baseline repos |
| Goal | Roadmap step 3: "adopt each repo's existing linter and type-check config when proposing standards" ([roadmap.md](../roadmap.md)) |

## Goals and non-goals

Goals:

- Read each supported linter's config at a revision, deterministically, without running anything from the tree.
- Map the settings Forge's checks care about (line length, target version, disabled rules, per-file ignores, explicit selections) into the proposed standards, so Forge doesn't flag what the repo's linter deliberately allows.
- Record every setting with its source file and what Forge did with it, for review.
- Keep anti-gaming intact: a config can't switch off a defect-tier check or one of Forge's own rules without a person deciding so.
- Standard library plus existing dependencies only (`tomllib`, PyYAML, `json`).

Non-goals:

- Changing Complexity or Readability thresholds. They come from locked specs; the repo's values are recorded, not applied.
- Executing JavaScript configs, following `extends`, or resolving shareable configs and plugins.
- Type-check configs (mypy, tsc strictness). A follow-up.
- Writing the live standards file. A person saves the proposal.

## Design

```mermaid
flowchart LR
    T["tree at --rev<br/>(git cat-file)"] --> R["lintconfig.read<br/>ruff · ESLint JSON/YAML · golangci · clippy · clang-tidy<br/>JS configs: present, not read"]
    R --> S["Setting records<br/>source file + key + kind"]
    D["Forge defaults +<br/>reviewed .forge/standards/&lt;lang&gt;.yaml"] --> J
    S --> J["adopt.judge<br/>tier, Forge rules,<br/>what Forge runs"]
    J -->|adopted| O["proposed override<br/>checks.lint.ignore / per_file_ignores<br/>line_length · target_version"]
    J -->|review · kept · native · recorded · not-needed| P["adopted_from_linters<br/>(provenance only)"]
    O --> Y[".forge/standards/&lt;lang&gt;.proposed.yaml"]
    P --> Y
    Y -->|person reviews, saves<br/>as &lt;lang&gt;.yaml on main| C["Compliance"]
    C --> F["lintignore.apply<br/>drops allowed lint findings<br/>never rule codes, never type/format/tests"]
```

**Reading** (`forge.lintconfig`). Root config files are read from git at the revision, like `propose-profile`, so the result doesn't depend on the working tree. Each linter's own precedence is followed (ruff: `.ruff.toml` > `ruff.toml` > `pyproject.toml`; golangci-lint: `.yml` > `.yaml` > `.toml` > `.json`; ESLint: a flat config makes legacy files stale). Each setting becomes a `Setting` with a kind (`ignore`, `per-file-ignore`, `select`, `line-length`, `target-version`, `complexity`, `naming`, `native`, …) and the codes it names, along with how those codes match: ruff prefixes, clang-tidy globs or exact names. Nested configs are listed, not read. Parse and shape errors make the file *malformed* and drop its settings; they never raise.

**Judging** (`forge.adopt`). Each switched-off code is judged against the effective standards for its language:

1. A code one of Forge's active rules names is `kept`.
2. A code Forge doesn't run is `not-needed` (ruff families outside `select`, ESLint rules outside typescript-eslint, golangci linters other than govet). A code only Forge's rules cover is `kept`.
3. Rust: clippy applies `clippy.toml` and Cargo's `[lints]` itself, so the rest is `native`.
4. Otherwise the most serious tier the code reaches decides. For a prefix or glob that's the worst tier of any tier prefix under it (ruff's `E` reaches `E7`, a defect). Defect gives `review`, which leaves the code out of the proposal; cosmetic or hygiene gives `adopted`.

An explicit selection is turned into the families it leaves out. For ruff, one level below the family, using the sub-prefixes Forge's tiers already name (`E1`…`E9`), so every code passed on is one ruff knows. For clang-tidy, a leading `-*` makes Forge's base families (`bugprone-*`, `performance-*`, `clang-analyzer-core.*`) count as switched off unless the list enables them. A family enabled only in part goes to `review`.

**Applying.** Two new optional standards fields, `checks.lint.ignore` and `checks.lint.target_version`; existing fields carry the rest (`line_length`, `per_file_ignores`). The Python runner passes `--target-version` to ruff. Compliance runs `lintignore.apply` on each language's lint findings, at base and head alike, before classifying them. It never drops a code an active rule names and never touches type, format, integrity or test findings. Python's per-file ignores are left to ruff, as before, so their globs keep ruff's meaning; other languages use Forge's globs (ESLint override patterns without a slash become `**/<pattern>`, as eslintrc matches them).

Doing the filtering once, after the run, rather than in each tool's flags means an unknown or newer code in a repo's config can't break the pinned tool (ruff stops on a selector it doesn't know), and every language gets the same, testable rule.

**Output.** One `.forge/standards/<language>.proposed.yaml` per language with settings. It holds the proposed override, built on the repo's existing reviewed override, plus `proposed_from` and `adopted_from_linters`, which Forge ignores when loading. Because a check override replaces the default's `per_file_ignores` table, the proposal writes the whole table, defaults included.

## Alternatives considered

- **Run each linter with the repo's own config.** Simplest mapping, but it breaks reproducibility (configs can pull in plugins and shared presets) and executes JavaScript configs. Rejected for the same reasons the runners use isolated mode.
- **Adopt every switched-off code, defect tier included.** Fewest false findings, but a lint config would then be a way to turn off Forge's bug and security checks. Rejected for anti-gaming: those go to `review`.
- **Pass ignores to each tool (`ruff --ignore`, `-checks=-x`, `go vet -x=false`, ESLint `"off"`).** Tool-native, but four code paths, and an unknown selector stops ruff entirely. Chosen only where the setting isn't a code switch (line length, target version) or where the tool already does it (ruff's per-file ignores).
- **Adjust Complexity and Readability thresholds from `max-complexity` and naming settings.** Those dimensions are scored by locked specs; changing their inputs per repo would need a new spec version and calibration. Recorded instead.

## Testing

`tests/test_linter_configs.py`, one fixture repository per linter built in a temporary git repo:

- ruff (`pyproject.toml`, `ruff.toml` precedence, `pycodestyle.max-line-length`), ESLint (commented JSON with overrides, YAML, `package.json`, flat and JS configs present but unread), golangci-lint (v1 YAML, v2 TOML without govet), clippy (`clippy.toml`, `[lints]`, `[workspace.lints]`), clang-tidy (`Checks` with `-*` and negations, `CheckOptions`).
- For each linter, a finding Forge raises under the defaults is not raised under the adopted standards, and a defect-tier or rule-named one still is.
- End to end through Compliance: a reviewed proposal on the target branch stops charging `E501` and keeps charging `B008`.
- The pinned ruff runs with the adopted line length and target version (skipped where ruff isn't importable; checked by hand with ruff 0.16.9).
- Combined repo through the CLI (one proposal per language, live file untouched, nested and vendored configs), malformed and wrongly shaped files, an existing reviewed override kept, determinism.

## Risks

- **A reviewer saves without reading.** Only cosmetic and hygiene codes are applied; defect-tier and rule-named ones need a hand edit.
- **Pattern meaning drifts between tools.** ESLint and golangci-lint use different glob dialects from Forge's; per-file ignores outside Python use Forge's globs, so an unusual pattern may match more or less than the linter's. The pattern is shown in the proposal for review. golangci-lint's path-regex exclusions aren't converted at all.
- **Settings Forge can't see.** `extends`, shareable configs and JavaScript configs can switch off rules the proposal never learns about. They're listed so the reviewer knows.
- **Prefix sub-families are approximate.** A ruff `select` that enables part of a family below the first digit (`E50`) is treated as enabling the whole sub-family.

## Follow-ups

- Validation on the baseline repos (needs network): run `propose-standards` on each, review, and compare Compliance findings before and after against each repo's own CI lint. This is the item's validation criterion and isn't done yet.
- Type-check configs: mypy (`strict`, `disable_error_code`, per-module overrides) and tsc strictness. The baseline's click reviews mostly come from mypy strictness.
- Nested configs (per-directory ruff and clang-tidy files) as path-scoped ignores.
- golangci-lint exclusion rules, converting simple path regexes to globs.
- `docs/compliance.md` describes `propose_standards` as writing `.forge/standards/<lang>.yaml` from `scan_repo`'s language list; align it with this command in a docs PR.
