# Risk: TypeScript `node:` imports count as concurrency imports

## Problem

Risk v2 sets a unit's `change_type` to 1 when the file "imports a concurrency library from
`concurrency_imports`" (spec/scoring/risk.v2.md). For TypeScript the list is
`[worker_threads, cluster]`. Node names its built-in modules two ways, `worker_threads`
and `node:worker_threads`, and Node's own documentation uses the `node:` form in its
examples. The matcher in `Risk._other_units` compared the import text as written, so a
file that does `import { Worker } from "node:worker_threads"` was scored as a plain body
change (`change_type` 0) instead of a concurrency change (1).

## Change

The match moves into a small module-level function, `imports_marker(language, imported,
marker)`. For TypeScript it drops a leading `node:` before matching; everything else is
the old expression unchanged (exact name, `marker/…` and `marker::…` sub-modules, and the
`<…>`/`"…"` forms for C++ headers).

## What can move

- Risk, TypeScript files only: a touched unit in a file importing `node:worker_threads`
  or `node:cluster` now gets `change_type` 1 instead of 0. That adds up to
  `0.10 × c` to the unit's risk, which can raise the Risk score and, near a threshold,
  move its gate (review above 40, block above 85).
- Python, Go, Rust and C++ results don't change. The spec file is unchanged.

## Trade-offs

- The `node:` scheme is handled in Risk's matcher, not in the code model, so other
  readers of TypeScript imports (Forge's own `banned_imports` rules) still see the
  prefixed name. That is left for a separate change.
- Only `node:` is stripped. Other schemes (`bun:`, `deno` URLs) name different modules
  and stay as written.
