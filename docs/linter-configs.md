# Standards from the repo's own linter configs

Forge runs its pinned linters in isolated mode, with its own standards as the only configuration, so two machines get the same findings. The catch: a repository that sets `line-length = 120` or switches off `E203` on purpose would see Forge flag exactly what its own linter allows. `forge propose-standards` closes that gap. It reads the repo's linter configs and drafts each language's `.forge/standards/<language>.yaml` from them, for a person to review.

```sh
forge propose-standards                 # writes .forge/standards/<language>.proposed.yaml
forge propose-standards --out-dir -     # prints the proposals instead
forge propose-standards --json          # everything found, as JSON
```

MCP: `propose_standards`. It reads the tree at `--rev` (default `HEAD`), so the same commit always gives the same proposal, and it never writes the live `.forge/standards/<language>.yaml`.

## What it reads

| Linter | Files (repository root) | What it takes |
|---|---|---|
| ruff | `.ruff.toml`, `ruff.toml` or `[tool.ruff]` in `pyproject.toml`, the first one ruff itself uses; `project.requires-python` | `line-length`, `lint.pycodestyle.max-line-length`, `target-version`, `select`/`extend-select`, `ignore`/`extend-ignore`, `per-file-ignores`, `mccabe.max-complexity`, `pep8-naming` (older top-level keys too) |
| ESLint | `.eslintrc.yaml`, `.eslintrc.yml`, `.eslintrc.json`, `.eslintrc`, `package.json`'s `eslintConfig` | rules set to `off`/`0`, `overrides[].files` with rules off, `max-len`, `complexity`, naming rules |
| golangci-lint | `.golangci.yml`, `.yaml`, `.toml`, `.json` (v1 and v2 layouts) | whether `govet` runs, `govet` `enable`/`disable`, `lll`, `gocyclo`, `gocognit`, `cyclop`, exclusion rules |
| clippy | `clippy.toml`, `.clippy.toml`; `[lints]` and `[workspace.lints]` in `Cargo.toml` | every `clippy.toml` key; lints set to `allow` |
| clang-tidy | `.clang-tidy` | `Checks` (negations and a leading `-*`), `CheckOptions` |

**JavaScript configs are never run.** A flat `eslint.config.*` or an `.eslintrc.js`/`.cjs` is listed as *present, not read*: loading it would execute code from the tree. When a flat config is present, a legacy `.eslintrc.*` beside it isn't adopted either, since ESLint 9 uses the flat config.

Configs below the root (`services/api/ruff.toml`, …) are listed as *present, not read*; vendored directories are skipped. A file that doesn't parse, or doesn't have the shape its tool expects, is reported as *malformed* and contributes nothing.

## What Forge does with each setting

Every setting goes into the proposal's `adopted_from_linters` list with the file it came from and one status:

| Status | Meaning |
|---|---|
| `adopted` | Applied in the proposal: a line length, a target version, or a code switched off whose Forge tier is cosmetic or hygiene |
| `review` | **Not** applied: it would switch off a defect-tier check (likely bugs, security), such as ruff's `B008`, ESLint's `no-misused-promises`, vet's `printf` or clang-tidy's `bugprone-*`. Add it by hand if the repo means it |
| `kept` | Not applied: one of Forge's own standards rules names that check. Forge's rules win; set the rule's `status: disabled` if that's intended |
| `native` | Nothing to do: the pinned tool reads this itself (`clippy.toml`, Cargo's `[lints]`, `.clang-tidy`'s `CheckOptions`) |
| `recorded` | No effect: complexity and naming thresholds are fixed by Forge's locked scoring specs, and some settings (ESLint's `max-len`, golangci's `lll`, `extends`, path-regex exclusions) aren't something Forge checks or follows |
| `not-needed` | No effect: Forge doesn't run that check (ruff's `D100`, a React plugin rule, golangci's `errcheck`) |

An explicit selection counts as switching things off: ruff's `select = ["E4", "E7", "E9", "F"]` leaves out `E1`, `E2`, `E3`, `E5`, `B`, `I`, `UP` and `S`, so the cosmetic ones are adopted and `B` and `S` go to `review`. A config with no `select` isn't read as a choice.

Adopted settings land in the standards fields Forge already uses: `checks.lint.line_length` and `checks.format.line_length`, `checks.lint.target_version` (passed to ruff as `--target-version`), `checks.lint.ignore` and `checks.lint.per_file_ignores`. When the proposal changes `per_file_ignores` it writes the whole table, defaults included, because a check override replaces the default table rather than merging into it. A repo's existing reviewed override is the starting point, so its rules and settings are kept.

## How the ignores apply

- **Python:** ruff codes are prefixes, as ruff reads them (`E5` covers `E501`). A prefix stops at the linter's name: `E` doesn't cover eradicate's `ERA001`, `A` doesn't cover `ASYNC230`, and `PL` covers pylint's `PLR0913`. Ruff's syntax errors are never dropped, `ALL` included. Per-file ignores are passed to ruff with ruff's own glob meaning.
- **Every language:** after the linter runs, Compliance drops `lint` findings whose code `checks.lint.ignore` (or, outside Python, `per_file_ignores` with Forge's globs) lists. Other tools' codes are exact names or globs (`modernize-*`).
- **Never dropped:** type errors, formatting, test-integrity findings, and any code an active standards rule names.

## Reviewing it

1. Read the `review` entries first. Each is a defect-tier check the repo switches off; decide whether Forge should too.
2. Check the `adopted` entries against what the team actually wants enforced.
3. Remove `proposed_from` if you like (Forge ignores it and `adopted_from_linters` when loading) and save the file as `.forge/standards/<language>.yaml` in a PR. Like every standards change, it takes effect once merged to the default branch.

Re-run it when the linter config changes; comparing two proposals shows what moved.

Design record: [design/2026-12-21-adopt-linter-configs.md](design/2026-12-21-adopt-linter-configs.md).
