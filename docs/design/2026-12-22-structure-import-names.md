# Structure: one edge per imported name

Status: **fix**. December 22, 2026. No spec changes: this makes the Python module graph do what `spec/scoring/structure.v2.md` (and v1) already say.

## Problem

The spec says *"An import becomes an edge to the longest module name it refers to."* `from pkg import mod` names both `pkg` and `pkg.mod`, so the code kept only the most specific target. It did that over **all** of a file's imports at once: any import of a submodule of `pkg` dropped the edge to `pkg` itself, including edges for names that live in `pkg/__init__.py`.

So a real cycle through a package's `__init__.py` was found or missed depending on an unrelated name:

```python
# src/app/__init__.py
settings = {}
from app import routes

# src/app/routes.py
from app import settings  # cycle app → app.routes found: Structure blocks
from app import settings, models  # the same cycle missed: Structure passes
```

The same happened with `import app.models` and `from app import settings` on separate lines, with relative imports (`from . import settings, models`) and with imports inside functions. This is the classic Flask-style circular import, and the block gate (`block_on_new_cycle`) never fired for it.

Forge's own tree shows the effect: `forge.runners.cpp` imports `RunResult` from `forge.runners` and also `forge.runners.common`, so its edge to `forge.runners` was dropped and the existing `forge.runners` cycle looked like two modules instead of six.

## Fix

`structure._targets` resolves each imported name on its own: every `import a, b` and `from x import a, b` is split into one statement per name, each goes through the unchanged `pyast.imports` (so relative imports resolve exactly as before), and the "keep the most specific" rule applies only within that one name. `from pkg import mod` is still an edge to `pkg.mod` alone; `from pkg import helper` is an edge to `pkg` wherever it appears.

The change is local to `src/forge/dimensions/structure.py`. `pyast.imports` and its other callers (Risk, fluff groups, the code model) are untouched.

## What can move

Only the Python part of **Structure**, and only for files that import both a name defined in a package and a submodule of that package:

| Signal | Effect |
|---|---|
| `cycles` | cycles through a package `__init__.py` that were missed are found; a new one **blocks** |
| `coupling`, `internals`, `layers` | the edge to the package is counted as a new edge when it is new at the head and crosses components or layers |

Base and head graphs are built the same way, so upgrading Forge doesn't make existing edges or cycles look new. No other dimension, spec, fingerprint rule or command changes.

## Trade-offs and assumptions

- **Per spec, not per runtime.** An edge to `pkg` for a name defined in `pkg` was already charged when it was the only import; this makes it consistent. Importing `pkg.mod` also runs `pkg/__init__.py` at runtime, but the spec counts the longest module named, so `import pkg.mod` alone is still no edge to `pkg`.
- **A few more edges.** `from pkg.storage import _engine, helper` is now two edges (to `pkg.storage._engine` and to `pkg.storage`), as the spec reads. On Forge's own tree that is 22 more edges (301 → 323) and no new cycle, only a larger existing one.
- **Reuse over rewrite.** Splitting statements and calling `pyast.imports` per name avoids a second copy of the relative-import logic (and a Reusability hit), at the cost of a few tiny AST nodes per import.

## Limits and follow-ups

- Relative imports that climb above the top-level package (`from .... import x` deeper than the tree) are resolved by `pyast.imports`'s slicing, which can point at a wrong package; Python would refuse them. Left for a separate fix in `pyast.py`.
- Imports under `if TYPE_CHECKING:` still count as edges, as the spec says.
