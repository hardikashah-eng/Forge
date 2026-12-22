# Public API defined under a module-level `if`, `try` or `with`

Status: **built** (bug fix). December 22, 2026.

No locked spec changes. `spec/scoring/breaks.v2.md` already says a public function or class that is removed, or whose signature breaks existing calls, is a break; the fix makes Forge see all of them.

## Problem

`pyast.public_symbols` collected public functions and classes from `tree.body` only, and public methods from a class's direct body only. Python code often defines API one level down, in statements that don't open a scope:

```python
try:
    from ujson import loads
except ImportError:
    def loads(text): ...          # fallback implementation

if sys.version_info >= (3, 12):
    class Parser: ...             # version-specific API

if TYPE_CHECKING:
    def typed(x: int) -> int: ...
```

Each of those names is importable from the module, but Forge didn't count it. On `main`, a PR that deletes `fetch` from inside `except ImportError:` while `src/pkg/app.py` imports and calls it gets **Breaks: pass, score 0, no items**. The same PR with `fetch` at top level gets **Breaks: block**. Signature changes (a new required parameter) were missed the same way.

`public_symbols` also feeds Maintainability's docs signal and Reusability's "new public API is documented and tested" signal, so new guarded public functions without docstrings or tests weren't counted there either.

## Fix

`public_symbols` now walks `_bound_here(body)` instead of `body`, for the module and for each public class. `_bound_here` returns a body's statements plus, in source order and at any depth, the statements inside its `if`/`else`, `try`/`except`/`else`/`finally` (and `try`/`except*`), `with`, `for`/`while` (body and `else`) and `match` cases. `def` and `class` bodies are not entered, so nested functions and nested classes stay out, as before.

- **`if __name__ == "__main__":`** — its body is skipped (it doesn't run on import, so nothing there is importable API); its `else:` is kept. Recognised by the unparsed test being `__name__ == '__main__'` or `'__main__' == __name__`.
- **A name defined in two branches** (`if …: def f(a)` / `else: def f(a, b)`) — the last definition in source order wins, the same rule `public_symbols` already applied to a name defined twice at top level.

## What can move

| Consumer | Effect |
|---|---|
| Breaks | Removing, or breaking the signature of, a guarded public function, class or method is now a break: `removed_used`/`signature_used` → gate **block** (or **review** with `Forge-Breaks:`), `removed_unused`/`signature_unused` → **review**. Score rises by the spec's points for each. |
| Maintainability (docs signal) | New guarded public symbols count toward the documented fraction; an undocumented one adds a "new public … has no docstring" item and lowers the signal. |
| Reusability (new-API signal) | New guarded top-level public symbols count; undocumented or untested ones lower the signal. |
| `codemodel` | `Module.public_types` now includes guarded public classes (nothing reads it in scoring today). |

Functions that `pyast.functions()` returns (Complexity, Readability, Risk, Scope) are unchanged here; open PR #101 covers them separately.

## Trade-offs and assumptions

- **`if TYPE_CHECKING:` stubs count as API.** They're what type checkers see, and callers import them under the same guard, so removing one breaks those callers' type checks. A new stub without a docstring will lower Maintainability's docs signal; stubs that are `...`-only usually carry no docstring. Accepted: they are public names.
- **Last definition wins** for names defined in several branches. A signature change in an earlier branch only isn't seen. Comparing every variant would need keyed definitions (see open PR #100 for functions) and is a follow-up.
- **Loops and `with` are included** to match PR #101's traversal for `functions()`, so both views agree once both land. Defining API in a loop is rare.
- **Duplicated traversal.** `_guarded_blocks` is close to PR #101's `_blocks`. It's written separately so this PR doesn't depend on #101 (no stacked PRs) and doesn't touch its lines; once both are on `main`, a small follow-up can make one call the other.
- **Not detected:** names bound by assignment (`fetch = _fast_fetch`), `from x import *`, and `__all__`. Unchanged from before.
