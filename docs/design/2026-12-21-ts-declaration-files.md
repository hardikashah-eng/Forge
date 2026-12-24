# Structure: TypeScript declaration files are reachable nodes

Date: 2026-12-21. Status: proposed.

## Problem

Structure v2 builds a TypeScript import graph whose nodes are "a file without its extension" and whose edges are relative imports "that resolve to a file in the tree" (`spec/scoring/structure.v2.md`, *Languages*). `_strip` in `src/forge/dimensions/structure.py` removed only the last suffix, so a declaration file `types.d.ts` became node `types.d`. TypeScript resolves `import type { T } from "./types"` to `types.d.ts`, but Forge looked for node `types`, found none and dropped the edge. The same held for `.d.mts` and `.d.cts`, and for `util/index.d.ts` (node `util/index.d`, so `./util` missed it).

Every import of a declaration file was therefore invisible: a cycle through a `.d.ts` file never blocked, and new layer breaks, internals and coupling into declaration files were never charged.

## Change

`_EXT` lists `.d.ts`, `.d.mts` and `.d.cts` ahead of `.ts`, `.mts` and `.cts`, so `_strip` removes a declaration file's whole extension: `types.d.ts` → `types`, `util/index.d.ts` → `util/index` → `util` (the existing `index` fold). Import resolution is unchanged; it now finds these nodes. Go and C++ don't use `_strip`; Rust only strips `.rs`, which is unaffected.

## Type-only imports

`import type { T } from "./types"` counts as an edge. The spec's wording is "a relative import", with no carve-out for type-only imports, and the code model already reports `import type` statements like any other import (they are `import_statement` nodes). A type-only cycle is still a cycle in the module graph a reader has to understand, even though it erases at compile time. Changing that would be a spec change (a new `structure.v3`), not this fix.

## Scores that can move

Only Structure, and only on PRs that change TypeScript files in trees with `.d.ts`, `.d.mts` or `.d.cts` files that are imported by a relative path. Edges that were dropped now count, so `cycles`, `layers`, `internals` and `coupling` (and the "N new import edges" note) can rise, the Structure score can fall, and a new import cycle through a declaration file now blocks, as the spec says. Python, Go, Rust and C++ results don't change; TypeScript graphs without declaration files don't change.

## Trade-offs and assumptions

- A source file and a declaration file with the same stem (`types.ts` beside `types.d.ts`) now share node `types`. TypeScript resolves `./types` to `types.ts` in that case, so one node is the right target; the declaration file's own imports are attributed to that node too.
- Declaration files for arbitrary extensions (`styles.d.css.ts` for `./styles.css`, TypeScript's `allowArbitraryExtensions`) become node `styles.d.css`, not `styles.css`, and stay unresolved, as before.
- Declaration files under `node_modules`, `dist` and the other skipped folders stay out of the graph, as before.
- No `tsconfig.json` is read: `paths`, `baseUrl` and `typeRoots` stay unresolved, as before.

## Follow-ups

- Arbitrary-extension declaration files (`.d.<ext>.ts`).
- `_TS_EXTS` in the same module is unused; remove it in a cleanup PR.

## Tests

`tests/test_structure_ts_declarations.py`: node names for declaration and ordinary files (8 cases, 4 fail on `main`), resolution of `./types`, `./util` and `../lib/api` to declaration files (6 cases, 5 fail on `main`), and end-to-end Structure scores where a PR closes a cycle through a `.d.ts`, `.d.mts` or `.d.cts` file and must block (3 cases) and adds a cross-component `import type` into a declaration file that must count as coupling (1 case); all 4 fail on `main`. The end-to-end tests read imports with a regex in place of the tree-sitter grammar, as #83's tests do.
