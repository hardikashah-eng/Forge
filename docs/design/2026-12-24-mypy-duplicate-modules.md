# Python typecheck: files with the same module name

Status: **built**. December 24, 2026. A bug fix in `src/forge/runners/python.py`; no scoring spec changes.

## The bug

Compliance passes every changed Python file to one `mypy` run. mypy names a file by its path up to the first directory without an `__init__.py`, so `tools/a/main.py` and `tools/b/main.py` are both the module `main`, and two `conftest.py` files in test directories without `__init__.py` are both `conftest`. Given both in one run, mypy stops before checking anything:

```text
tools/b/main.py: error: Duplicate module named "main" (also at "tools/a/main.py")
```

It exits 2, which Forge records as "typecheck could not run". The language becomes `incomplete`, the default policy's `on_check_error: block` blocks the PR, and type errors in those files are never reported. A PR that touches two such files is blocked for something it didn't do.

## The fix

Before running mypy, Forge works out each file's module name the way mypy does (crawl up through directories that hold `__init__.py` or `__init__.pyi`) and splits the files into as few runs as keep each module name once per run, in their original order. The findings of all the runs are combined. Each extra run gets its own cache directory (`mypy-cache-1`, …).

- No duplicate: one run of all the files, the same command as before (only the place of `--cache-dir` among the options moved).
- Any run mypy still refuses (a syntax error, a bad flag): the typecheck is still a check that could not run, never a pass.

## Why not `--explicit-package-bases`

It makes mypy name every file from the repository root, which removes the duplicates but breaks the common `src/` layout: in `src/pkg/x.py`, `import pkg.y` no longer resolves, so real type errors turn into `import-not-found` evidence gaps.

## Trade-offs and limits

- Files in different runs are checked separately. Imports between them are still followed (silently, as before), so per-file errors are the same.
- The module name is worked out by Forge, not asked of mypy. Where the two disagree (a tree whose root itself has an `__init__.py`, a `-stubs` directory), the worst case is today's behaviour for that case.
- Extra runs cost time only when duplicates exist: one more mypy run per extra copy of the most repeated name.
