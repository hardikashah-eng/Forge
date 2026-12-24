# Interrupted replays: a partly written last row no longer crashes the proof

Status: **built** (bug fix). December 22, 2026.

No locked spec changes. No dimension's score, gate rule or scorecard fingerprint changes. What changes is how `forge replay`, `forge proof-report` and `forge proof-coverage` read a `backtest.jsonl` file that a killed replay left behind.

## Problem

`forge replay` appends one JSON row per line to `backtest.jsonl` and flushes after each, so a rerun can resume. A replay that is killed (the proof workflow's 340-minute job timeout, Ctrl-C, a full disk) can stop in the middle of a row: the file then ends with part of a line, no trailing newline, not valid JSON. A row carries per-signal values for every dimension, so it can be larger than one write buffer and be cut anywhere.

On `main` that one line crashed every reader:

- `proof.load` (and so `forge proof-report` and `forge proof-coverage`) raised a `ValidationError`. The proof workflow uploads a timed-out shard's `out/` on `if: always()` and pools every shard, so one shard that ran out of time stopped the whole report, including the coverage table that exists to show such gaps.
- `replay._load` raised the same error, so the obvious fix, rerunning the shard to resume it, failed before scoring anything.
- Had the reader skipped the line, the resumed replay would have appended its next row straight onto the partial bytes, leaving damage in the *middle* of the file, where no reader can tell it from real corruption.

Both readers also split lines with `str.splitlines()`, which breaks at U+2028, form feeds and other separators that `model_dump_json` writes unescaped inside a title. Forge's own writers escape them (`json.dumps` with `ensure_ascii`), so this only bit hand-made or third-party files.

## What changes

A new module, `forge.rowfile`:

- `read(path)` returns the rows and whether a partly written last line was skipped. Only the **last** line, and only when it has **no trailing newline**, may be skipped; a last line without a newline that still parses is kept (the writer stopped between the row and its newline). Any other line that doesn't parse still raises. Lines end at `\n` only, and each is decoded on its own, so a cut inside a multi-byte character is just a partial line.
- `mend(path)` makes the file safe to append to: it truncates a partial last line away, or adds the missing newline after a complete one.

Callers:

- `proof.load` reads through `rowfile.read` and reports a skipped line through a new optional `warn` callback, which by default prints `forge: <path>: skipped a partly written last line (an interrupted replay)` on stderr. `forge proof-report` and `forge proof-coverage` get this without changes.
- `replay.run` calls `rowfile.mend` before loading, reports the cut through its `progress` callback (stderr for `forge replay`), and then scores that PR again.
- `replay._load` reads through `rowfile.read`.

## Outputs that can move

- A pooled proof report that crashed on `main` now completes. The PR whose row was cut is simply absent from the pool: `proof-coverage` shows its shard as incomplete (Scored one less than Planned), and every metric is computed on the rows that did load. No row that loaded on `main` is dropped or changed.
- A resumed replay that crashed on `main` now finishes; the cut PR is scored again, so the final `backtest.jsonl`, `metrics.json` and `backtest.md` are the same as for an uninterrupted run.

## Trade-offs and assumptions

- **Assumption:** a partly written row can only be the last line, because the writer appends and flushes one line at a time. Anything else is real damage and still fails loudly, rather than silently thinning the proof.
- **Trade-off:** `mend` edits the file on disk (truncation). The bytes it removes can't be parsed or recovered, and the PR is rescored, so nothing usable is lost; the alternative, leaving them and starting a new line, would put an unreadable line in the middle of the file.
- **Trade-off:** a skipped row in `proof-report` means one fewer PR in the pool. It is reported on stderr and visible in coverage, never hidden.
- `forge calibrate` still reads rows with its own loop and keeps the old behaviour; see follow-ups.

## Follow-ups

- Point `forge calibrate`'s reader (`commands/calibrate.py`) at `rowfile.read` so it tolerates the same files.
- Consider writing each row with one `os.write` of the full line, so an interruption mostly cuts at line boundaries.
