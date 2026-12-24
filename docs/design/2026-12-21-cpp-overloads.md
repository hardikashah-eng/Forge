# C++ overloads are separate public API

Status: **built** (this PR). December 21, 2026. No locked spec changes.

## The bug

`codemodel.Module.public()` returned `{qualname: Function}`. C++ overloads share a qualified name, so only the overload defined last survived. Breaks, Maintainability (`docs`) and Reusability (`shared_api`) all read `public()`:

| Change to `geo.h` (both overloads called from another file) | Before | After |
|---|---|---|
| Remove `area(int, int)` (defined last) | `area: removed parameter h` (signature_used, 25 points) | `public area(int, int) was removed` (removed_used, 30 points) |
| Remove `area(int)` (defined first) | nothing | `public area(int) was removed` (removed_used) |
| Add `area(int, int, int)` after the others | `area: new required parameter d` (signature_used, a false block) | no break |
| Add an overload, undocumented | not counted as a new public symbol | counted in `docs` and `shared_api` |

## The fix

- `Function` gains `overload: str = ""`. For C++ it's the parameter types and the function's own `const`/`volatile`/`&`/`&&` qualifiers, e.g. `(const std::string&, int) const`. Parameter names and default values are left out; whitespace is normalized. Every other language leaves it empty. It's filled in a post-pass over the file's function definitions, matched by line span, so the per-language function walk is untouched.
- `public()` keys a C++ name that has **two or more** public definitions in the file as `name + overload` (`ns::area(int)`). A name with one definition keeps its plain key, in every language, so nothing that isn't overloaded changes.
- New `codemodel.match_public(old, new)` maps each base key to the same function at the head, pairing equal keys first, then same name and same `overload`, then, per name, the one function left on each side (one function whose parameters changed, compared exactly as before). Base overloads still unpaired are gone.
- Breaks uses the pairing to find each base function's counterpart. Maintainability and Reusability ask the new `_langs.new_public(base, head)` (built on the pairing) which head functions are new, instead of each repeating `name in old`.

## Why these keys

The Breaks spec (v2) counts a public function that is removed, loses a parameter or gains a required one. An overload is a separate function to its callers, so each overload is its own entry. Keying *every* C++ function by its types would have made a type change on a non-overloaded function (`f(int x)` → `f(long x)`) a removal, which v2 doesn't call a break; so plain names stay plain and types only tell overloads apart.

## Trade-offs and assumptions

- When several overloads of one name change types in the same PR (or two become one), the unpaired base overloads are reported as removed. Pairing them by guesswork (source order, arity) could hide a real removal; over-reporting goes to review or a declared `Forge-Breaks:` trailer.
- Overloads that differ only in `noexcept`, return type or template parameters still collide (last wins), as before. They can't be overloaded on return type in C++ anyway.
- Two C++ definitions on the same lines (several functions on one line) share one `overload` value and collide as before.
- Callers are still found by bare name (`refs[lang][func.name]`), so "used" means any overload's name is used. Unchanged.

## Scores that can move

Only C++ files with two or more public definitions of one qualified name: Breaks (events, severity and gate), Maintainability `docs` and Reusability `shared_api`. Python, Go, Rust and TypeScript keys and results are unchanged.
