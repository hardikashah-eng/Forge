# Restoring trusted tests never writes through a symlink

Status: **built**. December 24, 2026. A bug fix in `testrun.prepare`; no spec, policy or gate rule changes.

## The bug

`forge tests run` runs the PR's code against the target branch's tests. `testrun.prepare` copies the head tree (keeping symlinks), then puts back every trusted test file and runner config file from the base with `shutil.copy2(base_file, dest / rel)`.

`copy2` opens the destination for writing and follows symlinks there. So a PR that replaces a trusted test file with a symlink to another file in the tree changes what the restore does:

- The base content of the trusted test is written **into the link's target**, overwriting another file in the prepared tree (a source file, another test, or `conftest.py`).
- The trusted path **stays a symlink**, so it shows whatever its target holds when the run starts. If the target is itself restored later, the trusted path shows that other file's base content.

The same happens when the PR replaces a directory above the trusted tests with a symlink to another directory.

A worked case, reproduced on `main` (25101e9a) with a temporary git repo:

| File | Base | Head |
|---|---|---|
| `lib_a.py` | `return a + b` | `return a - b` (broken) |
| `tests/test_a.py` | tests `lib_a.add` in `test_add` | symlink to `test_b.py` |
| `tests/test_b.py` | tests `lib_b.add` in `test_add` | unchanged |

On `main`, after `prepare`, `tests/test_a.py` is still a symlink and both paths show `test_b.py`'s content, so the trusted `test_a.py` never runs. Pytest reports `test_add` passed twice; test names are compared without their module, so nothing is reported as "ran at the merge base but not at the head". Compliance gets no test finding at all, and the broken `lib_a.add` goes unnoticed. With a symlink to a source file instead (`tests/test_a.py -> ../notes.py`), `notes.py` in the prepared tree is overwritten with the test's content.

Links that point outside the tree never get this far: `gitutil.export_tree` extracts with tarfile's `data` filter, which refuses absolute links and links that leave the tree. That handling is unchanged.

## The fix

- `prepare` restores a file when its path, or any directory on the way to it, is a symlink (`_through_link`), as well as when its content differs from the base. A link that already shows the base content is still replaced, because a later restore could change what it shows.
- `_restore` puts the base file in place without following links:
  - a symlinked directory on the way becomes a real directory holding a copy of what the link showed, so the PR's other files there stay visible. Runner config is left out of that copy (the PR's runner config never runs; the base's is restored by the same loop). When the link shows one of its own ancestors, the directory is left empty instead, since copying would never end;
  - the trusted path itself is unlinked if it is a symlink or a file, or removed if the PR put a directory there, and the base file is copied in as a regular file.

After the fix, the worked case runs the base `test_a.py` against the broken `lib_a.add`: `test_add` fails, and Compliance reports it (as `test-expectation-changed`, because the PR edited that test file; the tiering of that finding is unchanged).

## What can move

- `forge tests run` evidence for a PR that puts a symlink, or a directory, where a trusted test or base runner config file was: the trusted file now runs with its base content, other files keep their head content, and the path appears in `restored`.
- Through that evidence, Compliance findings (`test-failed`, `test-expectation-changed`, `test-not-run`) and the Compliance gate for such PRs. Same for `forge mutate` and `forge coverage-map`, which call `prepare` too.
- Nothing changes for PRs without such links: the restore condition and the copy are the same for regular files.

## Trade-offs and assumptions

- A linked directory is replaced by a copy, not left as a link. The prepared tree then differs from the head tree's layout at that path, but every file the link showed is still there except runner config.
- The copy reads from inside the prepared tree only; a link that resolves outside it (not possible after `export_tree`) gives an empty directory.
- A regular file where the base has a directory above a trusted test still raises, as on `main` (`mkdir` fails), which stops the run rather than producing evidence.

## Tests

`tests/test_testrun_symlinks.py`: eight cases, all failing on `main` and passing with the fix (one runs the full `collect` and `compliance.check` pipeline).
