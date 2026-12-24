# Output files of long-running commands: checked before the run

## Problem

`forge coverage-map --out`, `forge mutate --out` and `forge fluff-groups --json` wrote their
file with a bare `Path.write_text` after all the work was done. Reproduced on `main`:

- `--out evidence/map.json` where `evidence/` doesn't exist yet: the command ran the PR's
  tests (`coverage-map`, up to `--timeout`, default 1800 s), ran every mutant (`mutate`, up to
  `--max-seconds`, default 900 s, plus setup) or grouped the trees (`fluff-groups`), and then
  crashed with a `FileNotFoundError` traceback. The result was lost.
- `--out` naming a directory, or a path under a regular file, failed the same way, after the
  run, with `IsADirectoryError` or `NotADirectoryError`.

Other commands that write files (`forge calibrate`, `forge detect-drift`,
`forge propose-profile`, `forge propose-standards`, `forge ci-history`) create the parent
directory first, so a CI job that writes evidence into a fresh `evidence/` folder works
everywhere except these three.

## Change

A new module, `forge.outfile`, has two functions:

- `check(path)` runs before any work. It creates missing parent directories, as the other
  commands do. It returns a message for a path that names a directory, a path whose directory
  can't be created, or a directory or file that isn't writable.
- `write(path, text)` returns a message instead of raising when the final write fails (for
  example, the disk filled up during the run).

The three commands call `check` right after their argument checks and exit 2 with
`forge: --out <path>: <why>` (or `--json`) before opening the repository. A failed final write
also exits 2 with a message. `fluff-groups` now prints its Markdown before it writes the JSON,
so a failed write still shows the groups.

## What can change

- No score, gate, signal, spec or fingerprint changes. Nothing under `spec/scoring/` changes.
- Evidence files have the same contents.
- `--out` into a missing directory now succeeds: the directory is created.
- A bad `--out` exits 2 with a one-line message before the run, where `main` raised a traceback
  (exit 1) after it.
- If the run then fails (for example, an unknown `--base`), the created directory stays, empty.

## Tests

`tests/test_outfile.py` has 12 tests:

- 6 call the three commands. All 6 fail on `main`: 3 with `FileNotFoundError` for a new
  directory, and 3 because the run starts (a stubbed `collect` that must not run is called)
  for a directory or a path under a file.
- 6 test `outfile.check` and `outfile.write` directly. They exist only on this branch. One of
  them, the read-only directory case, is skipped when the tests run as root.

## Trade-offs and assumptions

- **Directories are created before the run.** This matches the other commands. A failed run
  can leave an empty directory behind.
- **Writability is checked with `os.access`.** That can't foresee every failure (a full disk, a
  directory removed during the run), so the final write is still guarded.
- **No new option.** `-` for stdout isn't added. These commands take a required file path.
- The MCP tools `coverage_map` and `mutation_report` aren't changed here, because #121 rewrites
  how they resolve `out_path`.
