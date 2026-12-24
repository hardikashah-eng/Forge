# Maintainability: packages whose names start with "http" are dependencies

Status: **built**. December 24, 2026. No locked spec changes.

## Problem

Maintainability's `dependencies` signal counts dependency names declared at the head but not at the base, in `pyproject.toml` and `requirements*.txt` (spec `maintainability.v2`). The name reader skipped every line that starts with `"http"`, meant for bare URLs (`https://…/pkg.whl`). The test was a plain prefix check, so it also skipped real packages whose names start with those letters: `httpx`, `httplib2`, `http-ece`, `httpcore` and so on.

A PR that added `"httpx>=0.27"` to `[project] dependencies` had no `new dependency httpx` item and a lower `dependencies` count, so Maintainability scored it higher than the spec says.

The same check let other links through as fake package names: `hg+https://…#egg=x` counted as a new dependency `hg`, and `file:///…` as `file`.

## Change

`_names` in `src/forge/dimensions/maintainability.py` now skips:

- lines starting with `-` (pip options such as `-r`, `-e`, `--hash`), as before;
- lines starting with `git+`, as before;
- lines that start with a URL scheme followed by `://` (`https://`, `http://`, `git+ssh://`, `hg+https://`, `file:///`).

Every other line is read for its package name, as before. `name @ https://…` still counts as `name`.

## What can move

- **Maintainability**: the `dependencies` signal can rise for PRs that add a package whose name starts with `http`, and the score can drop. A `new dependency <name>` item now appears for each. It can fall for PRs whose requirements files add `hg+`, `svn+`, `bzr+` or `file://` links, which used to count as fake names.
- The gate can move only through Maintainability's own thresholds. Compliance, Security and the other dimensions don't change.
- Fingerprints change only for PRs where those counts change.

## Trade-offs and assumptions

- A URL is recognised by a scheme followed by `://`, as in pip's requirement files. A `scheme:path` form without `//` isn't treated as a link. pip doesn't use that form for package links.
- Kept `git+` as its own prefix so nothing that was skipped before is now counted.

## Tests

`tests/test_maintainability_dependency_names.py`: three cases. All three fail on `main` and pass with this change.
