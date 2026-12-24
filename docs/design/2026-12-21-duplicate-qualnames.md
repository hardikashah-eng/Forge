# Same-named Python functions are paired one to one (Complexity, Scope)

## Problem

Complexity and Scope's formatting check pair each touched head function with its base version
through a dict keyed by qualified name (`{f.qualname: f for f in pyast.functions(base)}`).
Several functions can share a qualified name, and the dict keeps only the last of them:

- a property's getter and its `@x.setter` / `@x.deleter` (both `Box.x`);
- `@overload` stubs and the implementation that follows them;
- a function defined twice in the same body.

So the getter was compared with the setter, and an `@overload` stub with the implementation.
Reproduced on `main` (25101e9):

| Change | Complexity on main | Correct |
|---|---|---|
| getter 0 → 3, setter at 3 | growth 0, no item (3 → 3) | growth 3.0, `Box.x: complexity 0 → 3` |
| getter edited, still 0, setter at 3 | growth −1.0, `Box.x: complexity 3 → 0` | growth 0, no item |
| an `@overload` stub edited, implementation at 4 | growth −1.0, `f: complexity 4 → 0` | growth 0, no item |

A false drop also offsets real growth elsewhere in the same PR, since growth is summed. In Scope,
a getter reformatted beside a setter was compared with the setter, so its lines were never
counted as fluff.

## Change

`pyast.keyed(functions)` returns the functions by a key that tells them apart, in source order:

- the first plain function keeps its qualified name, so a name defined once is keyed exactly as
  before;
- an accessor or stub adds its kind: `Box.x@setter`, `Box.x@deleter`, `f@overload`;
- each repeat of a key adds its occurrence: `g#2`, `f@overload#2`.

`@` and `#` can't occur in a qualified name, so no key collides with a real name. Complexity and
Scope's `_formatting_only` build both sides with `keyed` and look up by key. Item messages still
show the qualified name and line, unchanged.

## What could move

Only Python files that have same-named functions: Complexity's `growth` signal, its score and
gate, and its items; Scope's `fluff` signal, its score and its items. Peak complexity, Readability,
Reusability and the `dead` check are unchanged: they don't pair functions or only test names.

## Trade-offs and assumptions

- The locked spec says a function is *modified* if "a function with the same qualified name exists
  at the base". It doesn't say which one when there are several. This reads each accessor, stub
  and repeat as its own function. A setter added to an existing getter is now *new* (a `peak`
  item) rather than compared with the getter. The spec isn't edited.
- Stubs are paired by order among stubs; adding a stub in the middle compares later stubs with
  their neighbours. Stubs have complexity 0, so this moves nothing.
- Python functions under module-level `if`/`try` blocks are still not collected by
  `pyast.functions` (so `if X: def f` / `else: def f` isn't scored at all). Collecting them would
  move many scores and is a separate change.
- Go, Rust, TypeScript and C++ still key by qualified name in `codemodel` (C++ overloads are being
  handled for Breaks in #88).
