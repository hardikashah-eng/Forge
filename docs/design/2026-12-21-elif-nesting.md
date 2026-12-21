# Python `elif` versus `else: if` in nesting and complexity

Status: **built** (bug fix). December 21, 2026.

Nothing here changes a locked spec. The fix makes the Python code do what `readability.v1`/`v2` and `complexity.v1`/`v2` already say.

## Problem

Python's syntax tree is the same for these two:

```python
if a:            if a:
    ...              ...
elif b:          else:
    ...              if b:
                         ...
```

Both give an `If` whose `orelse` holds a single `If`. `forge.pyast` read that shape one way in one function and the other way in the other, and was wrong in both:

- **`max_nesting`** counted every `elif` as a level inside the `if` before it. A flat chain `if / elif × 5 / else` reported nesting **6**, so Readability listed it as a deeply nested function ("nesting 6", over the limit of 5) and its `nesting` signal sat at the bad anchor (6). The spec counts nesting of `if`, loops, `try`, `with` and `match`; an `elif` is a branch, not a level, and the code model already keeps `else if` chains flat for Go, Rust, TypeScript and C++.
- **`cognitive_complexity`** counted every `else:` whose only statement is an `if` as an `elif`: +1 instead of +1 for the `else` plus 1 + nesting for the `if`, and everything inside that `if` one level too shallow. `if a: … else: if b: if c: …` scored 4 instead of 7. The spec gives every `if` +1 plus its nesting level and only `elif`/`else` a flat +1.

## Fix

`pyast.elif_branch(node)` returns the `elif` that continues an `if`, or None. An `elif` starts in the same column as the `if` it continues (CPython puts the `If` node at the `elif` keyword); an `if` inside `else:` must be indented further, and a compound statement can't follow `else:` on the same line, so the column tells them apart without reading the source text. Both functions use it.

## Which scores can move

Python only, and only for functions the PR touches:

| Score | Moves when | Direction |
|---|---|---|
| Readability `nesting` (and the "nesting N" item) | a touched function has an `elif` chain | lower nesting, higher Readability |
| Readability `explained` | a touched function crosses complexity 15 because of `else: if` | can count one more complex function |
| Complexity `growth`, `peak` | a touched function has `else:` holding a lone `if` | higher complexity |

Scorecard fingerprints for such PRs change. Go, Rust, TypeScript and C++ don't move (they use the code model's own counting). Risk, Structure, Reusability, Scope, Breaks, Maintainability, Compliance and Security don't use either function.

## Trade-offs and assumptions

- Column comparison relies on CPython placing an `elif`'s `If` at the `elif` keyword, which holds for the supported Pythons (3.12+). The regression tests pin it.
- Scores for existing PRs can change on re-run. That is the fix, not drift: they were computed against the spec wrongly.
- `max_nesting` and the code model's Python `Function.nesting`/`complexity` share these functions, so both are fixed together.
