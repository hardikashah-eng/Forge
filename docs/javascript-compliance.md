# Compliance for JavaScript

Roadmap step 2a, backlog FRG-29. The quality dimensions already score `.js`, `.mjs`, `.cjs` and `.jsx` files ([javascript.md](javascript.md)); this adds the **Compliance** dimension: pinned type checking, linting and formatting, the standards' rules and test integrity, as every other language has.

## The standards

`standards/javascript.yaml` (version 0.1.0) is the reviewed default. A repo overrides it in `.forge/standards/javascript.yaml`, read from the target branch as for every language. It covers `**/*.js`, `**/*.jsx`, `**/*.mjs` and `**/*.cjs`; TypeScript files stay under `standards/typescript.yaml`, so no file belongs to both.

| Check | Tool | What runs |
|---|---|---|
| typecheck | `tsc` 5.9.3 | `tsc --noEmit --allowJs --checkJs`, with the nearest `tsconfig.json` or `jsconfig.json` (`-p`); with neither, on the PR's files with `--target es2022 --module preserve --skipLibCheck` |
| lint | ESLint 9.39.1 | `@eslint/js` recommended plus every rule the standards name; Node and browser globals everywhere, Jest's in the standards' test paths |
| format | Prettier 3.10.3 | the repo's JSON or YAML Prettier config if it has one without plugins, else defaults |
| tests | `npm test` | Jest or Vitest, detected from `package.json`, in the test sandbox (required) |

`globals` 17.15.1 is pinned beside them. Forge installs all of them once, outside the repo, with `--ignore-scripts`, in a toolchain directory of its own (separate from TypeScript's, so neither changes the other's versions). A version that differs from the pin is reported as a toolchain mismatch, as for every language.

### Rules

| Rule | Severity | Enforced by |
|---|---|---|
| `js.no-eval`: no `eval`, `new Function` or string timers | block | Forge's banned-call check and ESLint (`no-eval`, `no-implied-eval`, `no-new-func`) |
| `js.eqeqeq`: `===` and `!==` | warning | ESLint `eqeqeq` |
| `js.no-var`: `const` and `let` | warning | ESLint `no-var` |
| `js.no-unused-vars` | warning | ESLint `no-unused-vars` |

No rule needs a type-aware ESLint plugin: JavaScript has no declared types to give it, so `no-floating-promises` and the other typed TypeScript rules aren't in this set.

### Tiers

JavaScript declares no types, so `tsc --checkJs` infers them from the code and JSDoc. A `TS` error in a JavaScript file is a likely defect, not a proven one, and counts as **hygiene** (capped), where in TypeScript it's a defect. What ESLint proves wrong is a **defect**: a parse error, an undefined name (`no-undef`), assigning to a `const`, duplicate keys or arguments, unreachable code, `x === NaN`, a misspelled `typeof` result and the other cases listed in the standards' `defect` tier. Other ESLint rules are hygiene. A type library or module that can't be found is an evidence gap, as in TypeScript.

## Trust

The same rules as TypeScript ([trust-model.md](trust-model.md)): nothing from the tree runs. The repo's ESLint and Prettier JavaScript configs are never loaded (loading them would execute them), dependencies install without scripts, standards come from the target branch, and only findings the PR adds are charged.

## Mixed projects

A project with both TypeScript and JavaScript files is type checked twice: once by the TypeScript runner and once with `--allowJs --checkJs`. The JavaScript run keeps only diagnostics in JavaScript files, so a TypeScript error is charged once, to TypeScript.

If a `tsconfig.json`'s `include` leaves the JavaScript files out, tsc doesn't check them; a repo that wants them checked adds them, or a `jsconfig.json` beside them.

## Never checked

Minified and bundled files (`*.min.js`, `*.min.mjs`, `*.min.cjs`, `*.bundle.js`, `*.chunk.js`) are skipped, as the quality dimensions already skip them.

## What changes for a JavaScript PR

Before, a changed JavaScript file was *unscored code* and the gate applied `on_unscored_language`. Now it's scored: new findings cost points by the penalties every language uses, `js.no-eval` blocks, and a JavaScript language result with `tests: required` needs test evidence like TypeScript's. Python, Go, Rust, TypeScript and C++ results don't change: their standards, runners and toolchains are untouched.

## Not yet

- Proposing `.forge/standards/javascript.yaml` from a repo's own ESLint config (`forge propose-standards` reads ESLint settings for TypeScript only).
- One test run for a project with both TypeScript and JavaScript: today each language's evidence runs the project's tests.
- CommonJS exports as public API, and JavaScript in outcome labels ([javascript.md](javascript.md#not-yet)).

## Tests

`tests/test_javascript_compliance.py`: every suffix routes to JavaScript and none to TypeScript; a JavaScript change is scored, not unscored; `eval` blocks with no Node installed; assertion-free and trivial tests are caught; the ESLint config, the project lookup, tsc's arguments with and without a config, TypeScript diagnostics left out, a tsc that didn't type check failing closed, the tiers and the test-runner detection; and, with Node, one PR end to end (an inferred type error, `no-undef`, `==`, `var` and an unformatted file) plus Node and test globals not read as undefined.
