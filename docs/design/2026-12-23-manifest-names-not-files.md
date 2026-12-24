# Manifest names that aren't files

Status: **built** (bug fix). December 23, 2026.

No locked spec changes. No scoring rule changes: on any tree `forge score` could already score, every score, signal and gate is the same.

## Problem

Two dimensions look for dependency manifests by name and read whatever matches:

- Maintainability's `_dependencies` reads every `requirements*.txt` at the tree root, and `_other_dependencies` reads every `go.mod`, `Cargo.toml`, `package.json`, `vcpkg.json` and `conanfile.txt` anywhere in the tree.
- Structure's `_go_modules` reads every `go.mod` anywhere in the tree to resolve Go imports.

Neither checked that the match is a regular file. Git happily stores a **directory** with one of those names (a test fixture folder such as `fixtures/package.json/`), a **symlink to a directory**, or a **dangling symlink**. The exported tree keeps all three, so the read raised `IsADirectoryError` or `FileNotFoundError` and `forge score` (and the gate, the MCP score tool and anything else that scores) crashed with a traceback instead of producing a scorecard. One PR adding such a path was enough to break scoring of that PR and, once merged, of every later PR on the repo.

This is the same class of bug as #172, which fixed the `rglob("*.py")` loops in five other dimensions.

## Change

Each of the three loops now skips a match that isn't a regular file (`Path.is_file()`, which follows symlinks, so a symlink to a real manifest inside the tree is still read as before). The guard is local to each loop rather than a shared helper, so this change doesn't depend on #172's `pyast.python_files` and merges in either order with it.

## What can move

Only runs that crashed before. On those, the Maintainability `dependencies` signal now counts the real manifests and ignores the non-file paths, and Structure resolves Go imports against the real `go.mod` files only. A non-file path never declared anything, so nothing that used to be scored changes.

## Trade-offs and assumptions

- A symlink to a regular file is still followed, as before. The export's tar `data` filter already refuses links that leave the tree.
- A manifest that is a regular file but unreadable for another reason (permissions) still raises; exported trees are written by Forge itself, so that isn't expected.

## Follow-ups (not in this change)

- `custom_dimensions.load` reads every `*.y*ml` in the policy tree's dimension directory without an `is_file` check; a directory with such a name in the trusted policy tree would crash loading. That tree comes from the base or policy ref, so a PR can't add one by itself.
- `registry.entries` and `registry._verify_agent` read `*.yaml` in each agent directory the same way.
