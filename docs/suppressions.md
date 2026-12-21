# Suppressions a PR adds

Compliance and Security score what linters, type checkers and scanners report. Those tools honour inline suppressions, so a PR can make its own findings disappear by adding one: ruff skips a line with `# noqa`, mypy one with `# type: ignore`, ESLint one after `// eslint-disable-next-line`, clang-tidy one with `NOLINT`, and Semgrep, Bandit and gosec skip lines marked `nosemgrep` or `nosec`. Agents add these freely when a check fails.

Forge lists every suppression a PR adds, so a person can check each one names a rule and gives a reason. The list is **evidence: never scored, never gated and never part of a scorecard's fingerprint.**

```sh
forge suppressions --base origin/main            # Markdown table
forge suppressions --base origin/main --json     # every field
forge suppressions --base origin/main --fail-on security   # exit 1 if a security one is added
                                                           # (also: blanket, any; default none)
```

MCP: `suppression_report(repo_path, base, head)`.

`forge score` adds a *Suppressions added (informational)* section to the scorecard when the PR adds any, and nothing when it adds none. Formatter markers (`# fmt: skip`, `prettier-ignore`) hide layout, not findings, so they are counted in the summary but not listed, and a PR that adds only those gets no section. `--fail-on any` ignores them too; `--json` has them all. `--no-suppressions` leaves it out. The gate's scorecard gets it with no workflow change, because the section comes from `forge score` itself.

## What it finds

| Language | Markers |
|---|---|
| Python | `# noqa` (with or without codes), `# ruff: noqa`, `# flake8: noqa`, `# type: ignore[...]`, `# pyright: ignore[...]`, `# mypy: ignore-errors`, `# mypy: disable-error-code=`, `# pylint: disable=` and `disable-next=`, `# nosec`, `# pragma: no cover`, `# fmt: off` / `skip` |
| JavaScript, TypeScript | `eslint-disable`, `eslint-disable-line`, `eslint-disable-next-line`, `@ts-ignore`, `@ts-expect-error`, `@ts-nocheck`, `/* istanbul ignore */` (and `c8`, `v8`), `prettier-ignore` |
| Go | `//nolint[:linters]`, `//lint:ignore`, `//lint:file-ignore`, `// #nosec` |
| Rust | `#[allow(...)]`, `#[expect(...)]`, `#![allow(...)]` |
| C, C++ | `NOLINT`, `NOLINTNEXTLINE`, `NOLINTBEGIN`, `#pragma GCC/clang diagnostic ignored`, `#pragma warning(disable: …)`, `cppcheck-suppress` (MISRA deviations included), `LCOV_EXCL_*`, `coverity[...]` |
| Any code file | `nosemgrep`, `NOSONAR`, `codeql[...]` and `lgtm[...]`, `gitleaks:allow`, `pragma: allowlist secret` (detect-secrets), `trivy:ignore:`, `tfsec:ignore:`, `checkov:skip=` |
| Ignore files | each line added to `.semgrepignore`, `.gitleaksignore`, `.gitleaks.toml`, `.trivyignore`, `.trivyignore.yaml`, `osv-scanner.toml`, `.snyk`, `.bandit`, `.eslintignore`, `.prettierignore` |

Markers count only inside comments: Python's own tokenizer finds the comments, and for other languages a quote-aware scan finds where the comment starts. `"# noqa"` in a string, or a marker in Markdown, isn't a suppression. Rust attributes and C `#pragma` lines are directives and are read outside comments.

Each suppression has:

- **category**: what it hides from. `security` (scanners, Bandit, gosec, secrets, IaC, and any lint marker naming a security rule such as ruff's `S…`, `gosec`, clang-tidy's `cert-…` or Rust's `unsafe_code`), `lint`, `type`, `compiler`, `coverage` or `format`.
- **scope**: `line`, `next-line`, `block` (until re-enabled or the end of the item) or `file`.
- **rules**: the codes it names. A marker that can name rules but names none is **blanket**: it silences everything on its line or block.
- **reason**: the words after the marker in the same comment (`# noqa: S310 - fixed host`, `-- reason` for ESLint, `// reason` after `//nolint`), or none.

## What counts as added

The PR adds a suppression only if it adds more of that marker with the same codes than it removes, over every file it changes. Rewriting a line that already had `# noqa: E501`, or moving a `# type: ignore` to another file, adds nothing; those are counted as *moved*. Suppressions the PR takes away are counted as *removed*.

Forge reads both revisions with git and runs nothing from them. Files over 1 MB and binary files are listed as not read.

## Limits

- Not scored or gated. A repo that wants a hard stop can run `forge suppressions --fail-on security` as its own required check; it isn't part of Forge's gate.
- Comment detection outside Python is a heuristic: a marker inside a multi-line string or block comment may be missed or counted.
- Suppressions set in tool configuration (`per-file-ignores`, `extend-ignore`, an ESLint `overrides` block, a `.clang-tidy` `Checks:` line) aren't listed. Forge's Compliance check runs the configuration in its reviewed standards files, not the repo's, so those don't change Compliance; they do change the repo's own CI.
- The reason is shown, never judged: "fix later" counts as a reason.

Design: [design/2026-12-21-suppressions.md](design/2026-12-21-suppressions.md).
