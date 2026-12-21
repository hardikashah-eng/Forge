# Rust: restricted visibility isn't public API

Status: **built**. December 21, 2026. A bug fix in the code model; no locked spec changes.

## Problem

The code model decided whether a Rust function, trait, module or struct is public by asking whether it has *any* `visibility_modifier`. That node covers bare `pub` and also the restricted forms `pub(crate)`, `pub(super)`, `pub(self)` and `pub(in path)`, which keep the item inside its crate. So:

- Deleting an unused `pub(crate)` helper sent the PR to review under Breaks ("public API change with no callers"); deleting one still called from an unchanged file of the crate **blocked** it as an undeclared break, though nothing outside the crate can see it and the compiler already reports the missing callers.
- A new `pub(crate)` function counted as a new public symbol in Maintainability's docs count and Reusability's shared-API check.

The Breaks spec (`spec/scoring/breaks.v2.md`, *Languages*) defines Rust public API as "`pub` Rust items", the same line Python draws at a leading underscore: what other crates can call.

## Change

One helper, `_TreeSitter._rust_pub(node)`, is true only when the item's visibility modifier, with whitespace removed, is exactly `pub`. The three places that read Rust visibility use it: `_function` (functions and methods), `_scope` for `trait_item`/`mod_item` (whether items inside a module stay public) and `_scope` for `struct_item`/`enum_item` (`public_types`).

## What can move

| Score | Effect on PRs that touch Rust items with restricted visibility |
|---|---|
| Breaks | Removed or re-signatured `pub(crate)`/`pub(super)`/`pub(self)`/`pub(in …)` functions, and `pub` functions inside a `pub(crate) mod`, no longer count: fewer `removed_*`/`signature_*` items, lower points, and the review or block gate they caused goes away. |
| Maintainability | Such new functions leave the "new public symbols" docs count. |
| Reusability | Such new functions leave the shared-API count (doc comment and test). |

Bare `pub` items, Go, TypeScript, C++ and Python are unchanged.

## Trade-offs and assumptions

- **Crate boundary, not file boundary.** Removing a `pub(crate)` function still called elsewhere in the crate does break the build; Forge now leaves that to the compiler, as it does for a Python `_helper`. The alternative (count restricted items, but as "used" only inside the crate) needs crate membership in the references index; not worth it for a case the compiler already catches.
- **Reachability isn't modelled.** A `pub` item inside a private module, or not re-exported, is still counted as public when the module itself is `pub`, as before. Only the item's own modifier and its enclosing modules' modifiers are read.
- `public_types` is set for restricted structs and traits no longer; nothing outside the code model reads it today.

## Tests

`tests/test_rust_restricted_pub.py`: a small Rust file fed to the code model through stand-in tree-sitter nodes (runs without the grammar wheels), the helper on each modifier form, and the same file through the real pinned grammar (skipped where only the tree-sitter stand-in is installed). All but the last fail on `main`.
