# TypeScript module test files (.mts, .cts) are tests

Status: **built**. December 22, 2026. No locked spec changes.

## The bug

`standards/typescript.yaml` covers `**/*.mts` and `**/*.cts` files, but its `tests.paths` listed only the `.ts` and `.tsx` forms of `*.test.*` and `*.spec.*`. A test file written as an ES or CommonJS module, such as `src/geo.test.mts` or `src/geo.spec.cts`, was therefore TypeScript production code everywhere Forge asks "is this a test file?":

- **Compliance, test integrity.** Only files matching `tests.paths` are checked for removed, skipped or weakened tests. Emptying `src/geo.test.mts` raised no `test-removed` finding, so the "test(s) removed, skipped or weakened" gate reason never fired.
- **Trusted test evidence.** `forge tests run` copies the target branch's test files over the PR's (`tests.trusted_paths()`, which falls back to `tests.paths`). `.test.mts` and `.spec.cts` files were taken from the PR, so a PR could weaken them and still get trusted evidence.
- **Dimensions.** `_langs.changed` and `_langs.is_test_file` sorted these files as production: Maintainability's `tests` signal read 0 test lines for a PR that added `geo.mts` with `geo.test.mts`, and Complexity, Breaks, Reusability, Structure, Risk and Scope's dead-additions measured test code as production code.

## The fix

Add `**/*.test.mts`, `**/*.spec.mts`, `**/*.test.cts` and `**/*.spec.cts` to the default TypeScript `tests.paths`, so every suffix in `files` has its `.test` and `.spec` form. The standards version goes from 0.2.0 to 0.2.1 because the defaults changed (it shows up in `extends: forge:typescript@…` from `forge propose-standards`).

No code changes: every caller already reads `tests.paths`.

## What can move

For PRs that change `.test.mts`, `.spec.mts`, `.test.cts` or `.spec.cts` files only:

- Compliance can now report `test-removed`, `test-skipped`, `assertions-reduced`, `assertion-trivial` and `test-without-assertions` for them, and its gate can go to review or block on those findings.
- Trusted test runs use the target branch's copy of these files.
- Maintainability `tests` rises (test lines are counted as test lines); Complexity, Breaks, Reusability, Structure, Risk and Scope (dead additions) stop measuring these files as production code.
- The default TypeScript standards hash in every verdict fingerprint changes, so fingerprints for TypeScript repos change once.

A repo whose `.forge/standards/typescript.yaml` sets its own `tests.paths` keeps it: overrides replace the `tests` keys they name.

## Trade-offs and assumptions

- Assumed `.test.mts` and `.spec.cts` mean what `.test.ts` and `.spec.ts` mean (Jest, Vitest and Node's test runner all use these names).
- Scope's area count still uses the Python test globs for every language (`Context.is_test` defaults to `python`); that is a separate bug, left for its own PR because open PRs touch `scope.py`.
