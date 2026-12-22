# Functions defined under a module-level `if`, `try` or `with` are scored

December 22, 2026. Bug fix; no locked spec changes.

## Problem

`pyast.functions` walked only the top-level statements of a module and the bodies of classes. A function defined one block down was never collected:

```python
try:
    import fastjson

    def dumps(x): ...
except ImportError:

    def dumps(x): ...


if sys.version_info >= (3, 13):

    def now(): ...


if TYPE_CHECKING:

    class Proto:
        def call(self, a): ...
```

None of `dumps`, `now` or `Proto.call` existed for Complexity, Readability, Reusability, Risk or Scope. A PR could make such a function as tangled as it liked and Complexity reported `n/a` (no touched function). The locked specs don't make an exception: Complexity v2 and Readability v2 measure "Python functions and methods ... whose lines the PR adds or changes", and Risk v2 makes "a function or method in a non-test Python file" a unit.

## Fix

`if`, `try`/`try*`, `with`, `for`, `while` and `match` don't open a Python scope, so a `def` inside one belongs to the enclosing module or class. A new helper `pyast._blocks(stmt)` returns the statement blocks of such a statement (all branches: `else`, `elif`, `except`, `finally`, loop `else`, every `case`), and `functions()` visits them with the same qualified-name prefix and the same method flag. Results stay in source order.

Unchanged on purpose:

- Functions nested inside a function are still part of that function (its complexity counts them), as the spec's "nested functions ... raise the nesting level" describes.
- `pyast.public_symbols` (Breaks, Maintainability docs) still reads top-level statements only. That's a separate behaviour with its own scores; see follow-ups.

## What can move

Only Python files that define functions inside such blocks. For those files:

- **Complexity**: `growth`, `peak`, the score, the gate and items. Previously `n/a` when only a guarded function was touched.
- **Readability**: `length`, `nesting`, `explained`.
- **Reusability**: `reimplemented` (guarded base functions are compared, guarded new functions count).
- **Risk**: a change inside a guarded function becomes a function unit (its own fan-in, test gap, signature change) instead of the file-level unit, or, when another function was touched too, it is now counted instead of dropped.
- **Scope**: `fluff` (formatting-only guarded functions) and `dead` (guarded new functions join the count).

Forge's own source has no guarded functions, so its own scores don't move.

## Same-named branches

`try`/`except` fallbacks and `if`/`else` version branches define the same name twice. On `main`, Complexity, Scope and Risk index base functions by qualified name, so the last definition wins. #100 adds `pyast.keyed` so Complexity and Scope pair same-named functions one to one in source order; merging #100 first gives correct pairing for these branches too. Without #100, a changed first branch is compared with the base's last branch. Risk still indexes by qualified name after #100.
