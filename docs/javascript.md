# JavaScript

Roadmap step 2a. Several repos Forge scores (AIInfraTools among them) are mostly JavaScript, and until this change a `.js` file got no scorecard at all.

## What's scored

The code model reads `.js`, `.mjs`, `.cjs` and `.jsx` files as TypeScript's untyped subset, with the TSX grammar, so JSX parses in any JavaScript file. A JavaScript module carries the language `typescript`, which means every quality dimension measures it exactly as it measures a TypeScript file, by the same locked v2 specs:

| Dimension | What a JavaScript PR gets |
|---|---|
| Complexity | Cognitive complexity of every function it touches |
| Readability | Length, nesting, explained complexity; `camelCase` names, with `PascalCase` allowed for components and constructor functions in any JavaScript file (as in `.tsx`) |
| Scope | Formatting-only edits and new code nothing uses |
| Reusability | Clones, re-implemented functions, shared API |
| Maintainability | Doc comments on new `export`ed functions, new npm dependencies, coverage |
| Breaks | Removed or changed `export`ed functions that other files use |
| Risk | One unit per touched function; `worker_threads` and `cluster` imports are concurrency |
| Structure | Import cycles, layers, internals and coupling |

JavaScript and TypeScript share one namespace and one import graph: a TypeScript file that calls a JavaScript function uses it, and a cycle can run through both. In the graph a JavaScript file's node drops its extension, so `./lib` names `lib.js` as it names `lib.ts`.

Python, Go, Rust, TypeScript and C++ results don't change. No formula changed, so no spec changed. The grammar is the one TypeScript already uses (`tree-sitter-typescript`), so the fingerprint's grammar versions are the same.

## Which files are tests

A JavaScript file is a test where Jest and Vitest look by default: `*.test.js`, `*.spec.js` (and `.mjs`, `.cjs`, `.jsx`) and anything under `__tests__/`. The test paths in the TypeScript standards (`test/**`, `tests/**`, or a repo's own override) count for JavaScript too.

## What's never scored

Third-party and built code: anything under `node_modules/`, `dist/`, `build/`, `out/` and the other skipped folders, and minified or bundled files (`*.min.js`, `*.min.mjs`, `*.min.cjs`, `*.bundle.js`, `*.chunk.js`).

## Not yet

- **Compliance.** JavaScript files aren't in the TypeScript standards' `files`, so Compliance still doesn't check them: no ESLint, Prettier or `tsc --checkJs` yet, and Compliance's test integrity doesn't cover JavaScript tests. That needs a reviewed `standards/javascript.yaml` and a runner (backlog FRG-29).
- **CommonJS exports.** Public API is what's `export`ed. `module.exports = …` and `exports.name = …` aren't read yet, so in a CommonJS file Breaks, the docs signal and shared API see no public functions.
- **Imports written with the `.js` extension.** `./lib.js` resolves to `lib.js` once Structure strips JavaScript extensions from imports (open PR #83); extensionless imports resolve now.
- **Risk for `.mjs`, `.cjs` and `.jsx`.** Risk already counts `.js` as code; the other three suffixes are left to a small follow-up so this change stays clear of an open Risk PR.
- **Outcome labels.** `forge outcomes` and `forge backtest` don't count JavaScript-only fixes as code changes yet.

## Tests

`tests/test_javascript.py`: the suffixes, JSX in a `.js` file, Jest tests, generated and test files, each of the eight quality dimensions on a JavaScript change, JavaScript and TypeScript sharing names and the import graph, and one JavaScript PR measured in all eight dimensions with the same scorecard and fingerprint three runs in a row.
