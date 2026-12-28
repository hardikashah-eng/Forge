# Call graph and blast radius

Forge builds a resolved call graph of the Python code at the base and the head of every
PR. It's used in two places:

- **Blast radius**, a section of every scorecard: how connected the code the PR touches
  is. It's for the reviewer to read. It is **not scored, not gating and not part of the
  fingerprint**, so turning it on changed no score, gate or fingerprint.
- **The `call_graph` collector**, which a reviewed custom dimension in
  `.forge/dimensions/` can use as a signal ([dimensions.md](dimensions.md)). No built-in
  dimension uses it, and no default policy does.

Risk's own `fan_in` signal is unchanged: it still counts the files that mention a unit's
name ([scoring/risk.v2.md](../spec/scoring/risk.v2.md)).

## What's measured

For each Python function, method, class, module-level name (`LIMIT = 3`, a registry
table) and other module-level code the PR adds, changes or removes lines in (tests
excluded):

| Column | Meaning |
|---|---|
| Callers (files) | Other non-test files with a unit that uses this one directly |
| Reach (files) | Other non-test files with a unit that reaches this one through any chain of calls or references: its blast radius |
| Calls | Non-test units this one uses directly (fan-out) |
| Tests reaching | Test files with a unit that reaches this one |

A removed unit is measured as it was connected at the base, and marked *(removed)*.

**New module dependencies** lists module-to-module uses the head has and the base didn't,
between modules that already existed (a new module's own imports are expected).

The scorecard shows the 15 widest units, ordered by reach, then callers. On #200
(skip Python tests by what their decorators name):

| Unit | Lines | Callers (files) | Reach (files) | Calls | Tests reaching |
|---|---|---|---|---|---|
| `src/forge/codemodel.py` `_python_tests` | 11 | 0 | 20 | 3 | 93 |
| `src/forge/codemodel.py` `_py_skip_decorated` | 6 | 0 | 20 | 1 | 93 |
| `src/forge/codemodel.py` `<module>` | 2 | 0 | 0 | 0 | 3 |

Both functions are private, so no other file calls them, but 20 files reach them through
the code model: the blast radius that a direct count, or a name search, misses.

## How names are resolved

The graph is built from the exported trees, never by running code. A use is linked when
the name resolves through:

- the module's own top-level functions, classes and module-level names (each assignment
  is its own unit, linked to what its value uses, so a function that reads `LIMIT` doesn't
  inherit everything else the module's top level imports);
- its imports, relative ones included, following re-exports through `__init__.py`;
- `self.` and `cls.` inside a class, following base classes defined in the repository;
- `Class.method` and `module.name` chains.

A call `obj.method()` whose receiver can't be resolved is linked to the one method of
that name in the repository, if there is exactly one and the name isn't also a method of
a builtin or standard-library type (`str.join`, `dict.get`, `Path.resolve`, …; the fixed
list is `COMMON_METHODS` in `forge/callgraph.py`). Otherwise the call is left out and
counted: the scorecard says how many.

**Limits.** Dynamic dispatch (registries, plugins, `getattr`, dependency injection) is
seen only where the table or factory is a module-level name: users of the table reach
what it holds (`COLLECTORS` in `custom_dimensions.py`, for example). Other languages aren't graphed yet; the section says how many changed
non-Python files it skipped. Trees with more than 5,000 Python files aren't graphed, and
the section says so.

## The `call_graph` collector

```yaml
# .forge/dimensions/blast-radius.yaml  (reviewed, on the target branch)
id: blast_radius
title: Blast radius
status: active
direction: lower_is_better
applies_to:
  paths: ["src/**"]
scoring:
  method: weighted
  signals:
    - id: reach
      collector: call_graph
      params: { metric: reach }   # callers | reach | calls | new_edges
      good: 0
      bad: 50
      weight: 1
gates:
  review_above: 60
```

`callers`, `reach` and `calls` are the highest value among the touched units in the
dimension's paths; `new_edges` counts the new module dependencies from those files, one
finding each. When none of the dimension's files is Python, the signal is not measured, so
the dimension goes to review instead of passing.

## Why it isn't scored yet

A backtest on Forge's own history (243 merged PRs, Dec 2026) found that direct callers
resolved through the graph predicted later corrective changes better than Risk's
name-matching `fan_in`, and that fan-out was the strongest graph signal. But it rested on
one week of history, one repository and proxy labels, with only 5 PRs that Forge's own
outcome ledger labels bad. The graph is shown now so it can be backtested on more
repositories, with real outcomes, before any weight is proposed.
