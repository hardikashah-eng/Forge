# ESLint override patterns with `{a,b}` braces match what ESLint matches

Status: **built** (bug fix). December 22, 2026.

Nothing here changes a locked spec, a dimension formula or how Compliance tiers findings. The change is in how `forge propose-standards` reads one kind of ESLint setting.

## Problem

`forge.lintconfig` turns each `overrides[].files` pattern of a legacy ESLint config into a Forge glob, and `forge propose-standards` adopts the rules that override switches off as `checks.lint.per_file_ignores[<glob>]`. Compliance then drops ESLint findings on paths that glob matches (`forge.lintignore`).

ESLint matches those patterns with minimatch, which expands `{a,b}` alternatives before matching: `*.{test,spec}.ts` means `*.test.ts` and `*.spec.ts`. Forge's globs have no braces, so the pattern was kept as written and matched no path at all. Brace patterns are common in ESLint configs (`*.{ts,tsx}`, `**/*.{test,spec}.{js,ts}`).

Reproduction on `main` (25101e9):

```text
.eslintrc.json: {"overrides": [{"files": ["*.{test,spec}.ts"],
                                "rules": {"@typescript-eslint/no-unsafe-call": "off"}}]}
forge propose-standards  ->  per_file_ignores: {"**/*.{test,spec}.ts": [...]}
globs.match("src/a.spec.ts", "**/*.{test,spec}.ts")  ->  False
```

Once that proposal is saved, `no-unsafe-call` findings in `src/a.spec.ts` are still flagged, though the repo's own ESLint allows them: the exact config-mismatch noise the adoption exists to remove. Nothing said so; the setting was listed as `adopted`.

## Fix

`lintconfig._eslint_globs` expands brace alternatives (nested ones too, duplicates once) and then applies the existing rule that a slash-less pattern matches anywhere, to each alternative, as minimatch's `matchBase` does. Each resulting glob becomes its own per-file setting, the way two entries in `files` already did.

What stays as written, as minimatch reads it: a brace group without a top-level comma (`{a}`), an unclosed one, an escaped one (`\{a,b}`), and ranges (`{1..3}`).

A pattern that expands to more than 256 globs, or holds more than 64 braces, is reported as `malformed` and the file contributes nothing, rather than expanding without bound.

## What can change

- `forge propose-standards` (CLI and the `propose_standards` MCP tool): an ESLint override with braces now proposes one `per_file_ignores` glob per alternative instead of one glob that matches nothing; `adopted_from_linters` lists one entry per alternative.
- Compliance and the gate move only after a person saves such a proposal: ESLint `lint` findings the repo allows on those paths are dropped, so hygiene and cosmetic penalties can fall. Defect-tier codes still go to `review` and are never adopted.
- Standards already saved with a brace glob keep it until the proposal is regenerated; nothing rewrites them.

## Trade-offs and limits

- Only braces are handled. minimatch's character classes (`[jt]s`) and extglobs (`@(a|b)`) still have no Forge equivalent and still match literally; a follow-up could report such patterns as `not-followed` instead of adopting them.
- Ruff's per-file ignores are untouched: they are passed to ruff itself, with ruff's own glob meaning.
- `overrides[].excludedFiles` is still not read, so an adopted per-file ignore can cover more than ESLint's (unchanged by this fix).
