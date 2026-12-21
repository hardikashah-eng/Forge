# Suppressions set in tool configs

A PR can make findings disappear without touching a single line of code: it adds a rule to ruff's `per-file-ignores`, sets an ESLint rule to `"off"`, turns `strictNullChecks` off in `tsconfig.json`, puts `-bugprone-*` on a `.clang-tidy` `Checks:` line, gives a mypy module `ignore_errors = true` or a Cargo lint `allow`. Agents do this when a check fails, and a reviewer reading the code diff can miss a one-line config change.

Forge lists every setting a PR loosens in the tool configs it changes, so a person can check each one is meant. The list is **evidence: never scored, never gated and never part of a scorecard's fingerprint.**

```sh
forge config-suppressions --base origin/main                        # Markdown table
forge config-suppressions --base origin/main --json                 # every field
forge config-suppressions --base origin/main --fail-on compliance   # exit 1 if a setting Forge's
                                                                    # own Compliance run reads is loosened
                                                                    # (also: security, any; default none)
```

MCP: `config_suppression_report(repo_path, base, head, merge_base)`.

`forge score` adds a *Suppressions set in tool configs (informational)* section to the scorecard when the PR loosens a setting or changes a config Forge won't read, and nothing otherwise. `--no-config-suppressions` leaves it out. The gate's scorecard gets it with no workflow change, because the section comes from `forge score` itself.

Inline markers (`# noqa`, `// eslint-disable`, `NOLINT`) are a separate report.

## What reaches what

Each row says what the loosened setting reaches:

| Reaches | Meaning | Settings |
|---|---|---|
| **Forge's Compliance run** | Forge's own check reads this file from the PR's tree, so the PR changes what Forge reports | `tsconfig.json` (tsc runs with `-p tsconfig.json`), `Cargo.toml` `[lints]` and `clippy.toml` (cargo clippy reads them), `.clang-tidy` `CheckOptions` |
| repo scanner (its SARIF may feed Security) | a security scanner's setting or a security rule. If the repo's CI runs that scanner and hands its SARIF to the gate, the Security score sees fewer findings | Bandit `skips`, gosec `excludes`, ruff/flake8 `S…` codes, ESLint `no-eval` and `security/…`, clang-tidy `cert-…`, Rust `unsafe_code` |
| repo's own CI | only the repo's own CI: Forge runs that tool with its reviewed standards file instead | ruff and mypy (run in isolated mode), ESLint (Forge's own config), flake8, pylint, pyright, coverage, golangci-lint, `.clang-tidy` `Checks` (Forge's `-checks` starts with `-*`) |

`--fail-on compliance` is the narrow stop: a PR that relaxes what Forge's own run checks.

## What it reads

| Tool | Files | Loosening |
|---|---|---|
| ruff | `pyproject.toml` `[tool.ruff]`, `ruff.toml`, `.ruff.toml` | `ignore`/`extend-ignore` codes, `per-file-ignores`, codes dropped from `select`/`extend-select`, `exclude`/`extend-exclude`, `line-length` and `mccabe.max-complexity` raised |
| flake8 | `setup.cfg`, `tox.ini`, `.flake8` `[flake8]` | `ignore`/`extend-ignore`, `per-file-ignores`, `select` dropped, `exclude`, `max-line-length`/`max-complexity` raised |
| pylint | `.pylintrc`, `pylintrc`, `setup.cfg`/`tox.ini` messages-control sections, `[tool.pylint]` | `disable` added, `enable` dropped |
| mypy | `mypy.ini`, `.mypy.ini`, `setup.cfg`, `[tool.mypy]` and its `overrides` | `strict` off; a check flag going from on (explicitly or through `strict`) to off; `ignore_errors`, `ignore_missing_imports`, `disable_error_code`, `follow_imports = silent/skip` and check flags set false, globally or per module; `enable_error_code` dropped; `exclude` |
| pyright | `pyrightconfig.json`, `[tool.pyright]` | `typeCheckingMode` lowered, `report…` set to `"none"`/`false` or from error to warning, `ignore`/`exclude` added, `strict` paths dropped |
| Bandit | `[tool.bandit]` | `skips`, `exclude_dirs` (lines added to `.bandit` are in the inline report) |
| coverage | `.coveragerc`, `setup.cfg`/`tox.ini` `[coverage:*]`, `[tool.coverage]` | `omit`, `exclude_lines`/`exclude_also`, `fail_under` lowered |
| ESLint | `.eslintrc`, `.eslintrc.json`, `.eslintrc.yaml`/`.yml`, `package.json` `eslintConfig` | rules set to `off`/`0` (in `rules` or an `overrides` block, scoped to its `files`), rules from `error` to `warn`, `ignorePatterns`, `extends` entries dropped |
| tsc | `tsconfig.json`, `tsconfig.*.json`, `jsconfig.json` | `strict` and each strict-family flag going from on to off (a flag follows `strict` unless set), other check flags (`noImplicitReturns`, `noUncheckedIndexedAccess`…) off, `allowUnreachableCode` and the like on, `exclude` added |
| clang-tidy | `.clang-tidy` | `-check` entries added, checks dropped from `Checks` and `WarningsAsErrors`, any `CheckOptions` value changed |
| golangci-lint | `.golangci.yml`/`.yaml`/`.json`/`.toml` (v1 and v2) | `linters.disable`, `disable-all`, `enable`/`enable-all` dropped, `linters.default` lowered, gosec `excludes`, govet `disable`, `exclude-rules`/`exclusions.rules` (scoped to their `path`), `issues.exclude`, exclusion presets, excluded or skipped paths |
| rustc, clippy | `Cargo.toml` `[lints.*]` and `[workspace.lints.*]`, `clippy.toml`/`.clippy.toml` | a lint set to `allow`, a level lowered (`forbid` → `deny` → `warn`), clippy thresholds (`…-threshold`, `max-…`) raised, `disallowed-…` entries dropped, `allow-…` switches on |

A config in a subdirectory is scoped to it: `pkg/ruff.toml` ignoring `E741` reads *pkg/\*\**.

## What counts as loosened

Forge reads each config file the PR changes at the base (the merge base by default) and at the head, with `tomllib`, `json`, `yaml.safe_load` and `configparser`, and compares the settings, not the lines:

- A rule switched off at the head and not at the base, over every changed config file, is loosened. The same setting moved to another file (`.flake8` into `setup.cfg`, `ruff.toml` into `pyproject.toml`) is counted as *moved*.
- A value compares by direction: a limit raised, a level lowered, a strictness flag turned off. When a setting is missing at one revision, the tool's default is used where Forge knows it (ruff's line length 88, tsc's flags off, mypy's flags off but `strict_optional`); otherwise it isn't compared.
- A `CheckOptions` change is listed whichever way it goes, since Forge can't tell which direction is looser for an arbitrary option.
- Settings the PR restores or tightens are counted as *tightened*, not listed.

Nothing from the PR runs. JavaScript configs (`eslint.config.js`, `.eslintrc.js`) are listed as changed but not read, since reading them would run them. A file that doesn't parse, or is over 1 MB, is listed as not read, and nothing is guessed from it.

## Limits

- Not scored or gated. A repo that wants a hard stop can run `forge config-suppressions --fail-on compliance` (or `security`) as its own required check; it isn't part of Forge's gate.
- Only files the PR changes are read. Precedence between several configs for one tool (mypy reads `mypy.ini` before `setup.cfg`) isn't modelled: each changed file is compared with its own base.
- A `tsconfig.json` that `extends` another, or an ESLint `extends` preset, isn't followed: inherited values aren't compared.
- An ESLint rule or a Cargo lint that the PR stops setting at all is not listed, because the value it falls back to depends on presets Forge doesn't read.
- The table shows 40 rows and 8 rules per row; `--json` has everything.

Design: [design/2026-12-21-config-suppressions.md](design/2026-12-21-config-suppressions.md).
