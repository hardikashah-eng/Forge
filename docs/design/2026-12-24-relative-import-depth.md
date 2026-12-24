# Relative imports that climb above the repository

Status: **built**. December 24, 2026. Bug fix in `pyast.imports`; no spec change.

## The bug

`pyast.imports` resolves `from <dots><name> import ...` by dropping one package part per
dot after the first. It sliced the package's parts with `anchor[: len(anchor) - (level - 1)]`.
When the import climbs more than one level past the outermost package, that stop is
negative, and Python's slicing counts it from the end. The import then resolved to a
package *inside* the module's own ancestors:

```text
module pkg.sub.mod   from ....common import helper   -> pkg.common       (should be nothing)
module a.b.mod       from .... import x               -> a, a.x           (should be nothing)
module pkg.sub       (__init__)  from .... import y   -> pkg, pkg.y       (should be nothing)
```

The deeper the import climbed, the closer to the module it landed. Every caller took
the made-up names as real imports:

- **Structure** drew a false edge. With `pkg/common.py` importing `pkg.sub.mod`, adding
  `from ....common import helper` to `pkg/sub/mod.py` gave
  `new import cycle: pkg.common → pkg.sub.mod` and a **block**, plus a
  `new dependency pkg.sub.mod → pkg.common` coupling item.
- **Compliance** `banned_imports` / `banned_includes` rules (via `codemodel.parse`) could
  report `imports pkg.legacy` for a module the file never imports.
- **Fluff groups** and Risk's concurrency check read the same import set.

## The fix

A private helper, `_relative_base(package, level, name)`, does the resolution. It keeps
the existing rule that the repository's top is one level above the outermost package
(a repository can itself be a package, or be nested in one), so `level` may be one more
than the package's depth, exactly as before. Any deeper import names nothing in the
repository and resolves to `""`, so it adds no names.

Nothing changes for imports that stay inside the repository, including those in a
package's `__init__.py` (which resolve against the package itself).

## Trade-offs and assumptions

- **Repository top as a package level is kept.** Python itself rejects an import that
  climbs past the outermost package. Forge has always let one extra level resolve to the
  repository's top, since module names are taken from paths and a repository can be a
  package. Rejecting that too would change results for code that works today, so this
  fix only removes the wrap-around.
- **Above the repository is unknowable, so it's dropped.** The import may be valid in a
  larger package the repository sits in; nothing in the repository can be its target.
  Dropping it can only remove edges, never add them.

## Follow-ups (not built)

- `from ... import name` at exactly the repository's top (no module part) resolves to
  nothing, while `from ...x import name` resolves to `x`. The first could resolve to
  `name`; left as is to keep this change to the wrap-around.
- Risk calls `pyast.imports` without `is_package`, so a package's `__init__.py` resolves
  one level too high there. Risk only reads the top-level name, so the effect is small.
