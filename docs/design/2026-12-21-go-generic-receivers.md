# Go: methods on generic types belong to the type

Status: **built**. December 21, 2026. A bug fix in the code model; no locked spec changes.

## Problem

The code model named a Go method's scope after the **last** identifier in its receiver. For `func (s *Stack[T]) Push(v T)` that is the type parameter `T`, so the method became `T.Push`, not `Stack.Push`. Every generic type with a type parameter called `T` shared the one scope `T`:

- **Renaming a type parameter blocked the PR.** `Stack[T]` → `Stack[E]` changes no API, but Breaks saw every `T.*` method removed. With a caller elsewhere in the repo that is `removed_used`, so the gate blocked as an undeclared break.
- **Real removals went unseen.** `Module.public()` is keyed by qualname, so `Queue[T].Len` and `Stack[T].Len` collapsed into one `T.Len`. Deleting `Queue.Len` while `Stack.Len` stayed left `T.Len` in the new API, and Breaks reported nothing.
- Scope, Reusability, Maintainability and Risk match functions between base and head by qualname too, and their messages named `T.Push`.

## Change

A module-level helper, `_go_receiver_type(receiver)`, drops bracketed type parameters from the receiver text before taking the last identifier. `_function`'s Go branch calls it in place of the inline regex. Receivers without type parameters give the same name as before.

Go's grammar allows only type parameter *names* in a receiver (`[K, V]`, no constraints), so a bracket never nests there.

## What can move

Only PRs that change Go files with methods on generic types.

| Score | Effect |
|---|---|
| Breaks | Renaming a receiver's type parameter no longer counts as removing its methods (fewer `removed_*` items, lower points, a wrongly blocked PR passes). Removing or re-signaturing one generic type's method while another generic type keeps a same-named method is now reported. Item messages read `Stack.Push`, not `T.Push`. |
| Scope | "new X is not used anywhere" and reformat-only matching compare `Stack.Push` across base and head, so a type-parameter rename no longer makes every method look new. |
| Reusability, Maintainability | New-public-symbol and duplicate checks compare by the real type; messages name it. |
| Risk | Per-function units for generic methods are keyed by the type, so two types' same-named methods are no longer merged. |

Python, Rust, TypeScript, C++ and non-generic Go methods are unchanged.

## Trade-offs and assumptions

- **Text, not the syntax tree.** The fix keeps the existing approach of reading the receiver's source text, so it behaves the same with and without the grammar wheels. Reading the `generic_type` node instead would be stricter but would split the logic across two paths for the same answer.
- **ASCII identifiers.** As before, only ASCII identifiers are read; a type named with non-ASCII letters is still mis-scoped. Not changed here to keep the fix narrow.
- **Methods on unexported types** (`func (c *client) Get()`) still count as public because the method name is capitalised. The spec says "exported Go functions and methods" and such methods can be reached through interfaces, so that's left as is.

## Tests

`tests/test_go_generic_receivers.py`: the helper on each receiver form; a Go file fed through stand-in tree-sitter nodes (runs without the grammar wheels); Breaks end to end on a real git repo with the stand-in parser, for a type-parameter rename and for a shadowed removal; and the same file through the real pinned grammar (skipped where only the tree-sitter stand-in is installed). All but the last fail on `main`.
