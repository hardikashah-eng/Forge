# Maintainability: dependency manifests of any shape score instead of crashing

Status: **built** (bug fix). December 21, 2026. No spec file changes.

## Problem

Maintainability's `dependencies` signal reads every `package.json`, `vcpkg.json` and `Cargo.toml` in the base and head trees (outside `node_modules`, `vendor`, `target` and `.git`). The readers caught parse errors but assumed the parsed value had the shape a real manifest has:

| File | Input | Before |
|---|---|---|
| `package.json` | top level `[]`, `null`, a string or a number | `AttributeError`: `forge score` stops with a traceback |
| `vcpkg.json` | same | same |
| `Cargo.toml` | `target = "x"` (not a table) | same |
| `package.json` | `"dependencies": "lodash"` | one-letter dependencies `npm:l`, `npm:o`, … |
| `vcpkg.json` | `"dependencies": "zlib"` | `vcpkg:z`, `vcpkg:l`, … |

Because the whole tree is read, one test fixture named `package.json` that holds a JSON array breaks scoring for **every** PR in that repository, including Python-only ones. The crash isn't fail-closed: no scorecard, no gate verdict, no SARIF, just a stack trace in CI.

## Change

`src/forge/dimensions/maintainability.py` only:

- `_npm_dependencies`: a top level that isn't an object declares nothing; each of the four sections counts only when it is an object.
- `_vcpkg_dependencies`: a top level that isn't an object, or `dependencies` that isn't a list, declares nothing.
- `_cargo_dependencies`: a `target` that isn't a table is skipped (the other sections were already guarded).

Well-formed manifests read exactly as before.

## What can change

- PRs in repositories holding such a file now get a Maintainability result (and therefore a scorecard, a gate and a fingerprint) where `forge score` used to crash.
- PRs that add a manifest with a string section no longer list one-letter "new dependency" items, so the `dependencies` signal's count, Maintainability's score and possibly its gate can move toward better. The scorecard fingerprint changes for those PRs only.

## Trade-offs and assumptions

- A section of the wrong type is treated as declaring nothing, not as an error. npm and vcpkg reject such manifests themselves; Forge's job here is counting new dependencies, not validating manifests. The alternative (marking the signal incomplete) would add a reason line nobody can act on for a fixture file.
- `"dependencies": ["a", "b"]` in `package.json` used to count `a` and `b`; it now counts nothing, since npm requires an object there.

## Limits and follow-ups

- A manifest nested deeply enough to hit Python's recursion limit in `json.loads` raises `RecursionError`, which isn't caught. Not seen in practice; left alone.
- `Dimension.run` doesn't catch exceptions from `score`, so any other crash in a dimension is still a traceback rather than `on_check_error`. That is a wider change to a shared file and belongs in its own PR.
