# Structure: TypeScript imports written as `.js` or `/index`

Date: 2026-12-21. Status: proposed.

## Problem

Structure v2 builds a TypeScript import graph whose nodes are files without their extension, with `index` folded into its folder, and whose edges are relative imports "that resolve to a file in the tree" (`spec/scoring/structure.v2.md`, *Languages*). The resolver only stripped TypeScript extensions from the import text, so two common ways of writing an import resolved to nothing:

- **The compiled extension.** Under `moduleResolution` `node16` and `nodenext` an ESM import must name (and `bundler` allows it) the JavaScript file the source compiles to: `import { b } from "./b.js"` for `b.ts`. Forge looked for a node called `src/b.js`, found none, and dropped the edge. The same for `.jsx` (→ `.tsx`), `.mjs` (→ `.mts`) and `.cjs` (→ `.cts`).
- **An explicit index.** `"./util/index"` and `"./util/index.js"` name `util/index.ts`, whose node is `util`. Forge looked for `util/index` and dropped the edge.

A NodeNext codebase therefore had no TypeScript edges at all: no new cycles, layer breaks, internals or coupling were ever charged, and a PR that closed an import cycle passed the cycle gate.

## Change

`_ts_target(rel, imp)` in `src/forge/dimensions/structure.py` turns a relative import into a node: normalise `.`/`..`, strip a JavaScript extension (`.jsx`, `.mjs`, `.cjs`, `.js`) or else a TypeScript one, then fold a trailing `/index` into the folder, the same fold `_node_of` applies to files. `_resolve_other` calls it for TypeScript; Go, Rust and C++ are untouched.

## Scores that can move

Only Structure, and only for PRs that change TypeScript files in trees whose imports use the compiled extension or name `index` explicitly. Edges that were dropped now count, so on such PRs `cycles`, `layers`, `internals` and `coupling` can rise (the score falls) and a new TypeScript import cycle now blocks, as the spec says it should. Python, Go, Rust and C++ results are unchanged; extensionless and `.ts`-suffixed TypeScript imports resolve as before.

## Trade-offs and assumptions

- Nodes don't keep their extension, so `./a.mjs` resolves to whichever of `a.ts`/`a.mts` exists, not strictly to `a.mts`. TypeScript would reject a mismatched pair; treating it as an edge is the conservative reading for a structure check.
- A real `.js` file with no TypeScript source isn't a node (the graph is TypeScript files only), so `./legacy.js` still resolves to nothing, as before.
- No `tsconfig.json` is read: `paths` aliases and `baseUrl` imports stay unresolved, as before.

## Follow-ups

- Declaration files: `types.d.ts` becomes node `types.d`, so `./types` doesn't reach it.
- `tsconfig` `paths`/`baseUrl` aliases.

## Tests

`tests/test_structure_ts_imports.py`: the resolver table (14 cases, 8 fail on `main`) and an end-to-end Structure score where a PR closes a cycle through `./b.js`, `./b/index.js` or `./b/index` and must block (3 cases, all fail on `main`). The end-to-end test reads imports with a regex in place of the tree-sitter grammar, so it runs without the grammar wheels.
