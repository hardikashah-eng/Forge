# C++ functions declared in headers are public API

Status: **built** (this PR). December 21, 2026. No locked spec changes: this makes the code match Breaks v2 as written.

## The bug

Breaks v2 (*Languages*) says C++ public API is "functions declared in headers". The code model kept only function **definitions**: in `_TreeSitter._function`, a `declaration` or `field_declaration` with a function declarator returned early (`# declarations only describe API; definitions carry code`). The usual C++ layout, prototypes in `geo.h` and definitions in `geo.cpp`, therefore had no public API at all: the header held no definitions, and the `.cpp` definitions aren't public (not in a header, not in a class body).

| Change, with `area` called from another file | Before | After |
|---|---|---|
| Remove `int area(int w, int h);` from `geo.h` (and its definition from `geo.cpp`) | nothing | `public area(w, h) was removed` (removed_used, block) |
| `area(int w, int h)` → `area(int w, int h, int u)` in the header | nothing | `area(w, h): new required parameter u` (signature_used, block) |
| `scale(int, int)` → `scale(int)` | nothing | `scale(int, int): removed parameter int` (signature_used, block) |
| Remove `int at(int i);` from `struct Grid` in the header | nothing | `public Grid::at(i) was removed` (removed_used, block) |
| Remove an uncalled prototype | nothing | removed_unused (review) |
| Add a prototype or an overload; turn a prototype into an inline definition with the same parameters | nothing | nothing |

## The fix

- `codemodel.Module` gains `declarations: list[Function]`. A C++ function declaration (a prototype, including a method declared in a class body) goes there when it would be public by the existing rule (not `static`, not in an anonymous namespace, public access in a class) **and** the file is a header (`.h`, `.hh`, `.hpp`, `.hxx`). Prototypes in source files, function-pointer variables (`void (*f)(int);`) and test macros are left out.
- Declarations are kept out of `Module.functions`, so `public()`, Complexity, Readability, Maintainability, Reusability and Scope see exactly what they saw before. Only Breaks reads `declarations`.
- The C++ branch of `_function` moved into `_cpp_function`, and building a `Function` into `_add`, so definitions and declarations share one path. Definitions are modelled exactly as before.
- `_langs.changed_prototypes(base, head)` lists base prototypes the head doesn't keep: a prototype is kept when the head header declares or defines a public function with the same qualified name and parameters. What's left of one name pairs only when exactly one head function of that name is left over; otherwise it's removed. Prototypes of a function the base header also *defines* are left to the existing definitions' check, so nothing is counted twice.
- `Breaks._prototypes` scores those like definitions: same events, points, criticality and "used" rule (the name appears in another C++ file the PR doesn't change). Parameter changes use `_langs.lost_and_required`, which counts parameters as multisets, because an unnamed prototype parameter stands for its type (`f(int, int)`), so a lost `int` is still seen.

## Why a separate list, not `functions`

Putting prototypes in `functions` would have moved Maintainability (`docs`), Reusability (`shared_api`, clones), Readability and Scope for every C++ header, and would have collided with definitions of the same name in headers. Breaks is the only dimension whose spec talks about declarations, so only Breaks reads them. It also keeps this change out of the lines open PRs #85, #87 and #88 edit (`public()`, `match_public`, the Breaks comparison loop).

## Trade-offs and assumptions

- **More blocks on C++ PRs.** Headers of prototypes now have public API, so removals and signature changes there can block (or need a `Forge-Breaks:` trailer). That is what the spec says; it was a missed break before.
- **Parameter names count**, as for every language's definitions: renaming a prototype's parameter reads as "removed parameter a, new required parameter b". In C++ names don't matter to callers, so this can over-report; it's the existing rule, kept for consistency.
- **"Used" is by bare name.** The `.cpp` that defines a prototype names it too, so if a PR removes a prototype but leaves the definition's file untouched, that file counts as a caller (`removed_used`, block, not review). Removing both, the normal case, changes both files, and changed files never count as callers.
- **Overloads** are told apart by parameter names (or types, when unnamed), not by #88's `overload` key, which is filled only for definitions. When several overloads of one name change at once, the unpaired ones are reported as removed, as #88 does for definitions.
- Macro-annotated prototypes (`API_EXPORT int f(int);`) are whatever tree-sitter makes of them; the stand-in tests can't check that, and the real-grammar test is skipped where only a stand-in for tree-sitter is installed.

## Scores that can move

Only **Breaks**, only for changed or deleted C++ headers (`.h`, `.hh`, `.hpp`, `.hxx`) that held public prototypes at the base: new `removed_*` / `signature_*` events, severity and gate. Python, Go, Rust and TypeScript, and every other dimension, are unchanged (declarations stay out of `functions` and `public()`).

## Follow-ups

- After #88 merges, give declarations the same `overload` key so prototypes and definitions pair by parameter types.
- Optionally exclude the defining `.cpp` from a prototype's callers.
