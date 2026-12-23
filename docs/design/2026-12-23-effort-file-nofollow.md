# Read the agent's effort file without following links

Status: **built** (bug fix in `forge agent qualify`). December 23, 2026.

No locked spec changes. Scores, gates, pass/fail and the verdict are unchanged; what changes is what can land in a qualification report's `effort.reported`.

## Problem

`qualify.run_case` points the agent under qualification at `FORGE_EFFORT_FILE`, a path in the agent's own case folder, for the agent's own effort numbers. After the run Forge read it as itself with `effort_file.is_file()` and `read_text()`, both of which follow symlinks. The agent owns that folder while it runs, so it could replace the file with:

- a **symlink** to any JSON file the Forge user can read (an operator's settings, a credentials file in JSON). Its contents were copied into `effort.reported` in `report.json`, which is sealed, kept and may be shared with the registry. Reproduced on `main`: an agent whose whole command is `ln -s <file> "$FORGE_EFFORT_FILE"` put that file's keys into the report;
- a **hard link** to such a file, where the system allows it (`fs.protected_hardlinks=0`);
- **JSON that isn't an object** (`[1, 2]`). `reported` is typed as an object, so `report.json` was written but `load_report` refused it, and the run couldn't be onboarded or compared, with a validation error instead of a reason;
- a **very large file**, read into memory whole.

## The change

`run_case` calls a new private helper, `_reported_effort(path)`, which:

1. opens the path with `O_NOFOLLOW | O_NONBLOCK` (a symlink fails with `ELOOP`; a FIFO can't stall the run);
2. `fstat`s the open descriptor: not a regular file means no numbers, as before; a link count other than 1 is refused;
3. reads at most `EFFORT_FILE_MAX_BYTES` (64 KiB) and refuses anything longer;
4. requires a JSON object.

Every refusal is recorded as `{"error": "..."}`, the shape `main` already used for invalid JSON. No file still means `{}`.

## What could move

- `effort.reported` in `report.json` for a case whose effort file was a symlink, a hard link, over 64 KiB, or JSON that isn't an object: now an `error` entry instead of the contents (or, for a non-object, instead of an unloadable report).
- The report's fingerprint changes accordingly for those runs only.
- Nothing else: `reported` doesn't feed pass/fail, the gate, scores, the verdict, `report.md` or any effort totals.

## Trade-offs and assumptions

- **Parent folders.** `O_NOFOLLOW` covers only the last part of the path. The parent is the case folder Forge creates under the run's `work/cases/`, which Forge owns; the agent owns the case folder's contents, not its name, so it can't swap the folder for a link. No `openat` walk was added.
- **Hard links** are refused even when harmless. A well-behaved agent writes the file in place; this costs nothing for it.
- **64 KiB** is a guess at "a few counters"; a constant, easy to raise.
- **A folder or FIFO** at the path still means "no numbers" (as `is_file()` did), not an error, so those reports don't change.

## Tests

`tests/test_qualify_effort_file.py`: four end-to-end runs of the example suite's no-op case (symlink, hard link, non-object JSON, a plain file still reported) and nine checks of the reader (missing, FIFO, folder, oversized, four kinds of bad content, a symlink). On `main`'s `qualify.py`: the symlink, hard-link and non-object runs fail on the behaviour; the nine reader checks fail because the helper doesn't exist; the plain-file run passes on both.
