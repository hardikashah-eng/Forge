# Track records: end a last line that lost its newline before appending

Status: **built**. December 22, 2026. Changes `forge.registry.record` only; no locked spec changes.

## The bug

`forge agents record` appends one JSON line per merged PR to `track/<agent>.jsonl` in the agent registry, with `open("a")`. If the file's last line has no newline (someone fixed a typo in an editor that strips it, or saved it through a web editor), the new record is written straight after it:

```text
{"date": "2026-12-22", "pr": 1}{"date": "2026-12-22", "pr": 2}
```

`registry.track` then raises `JSONDecodeError`, so `forge agents show` and `forge agents compare` crash for that agent. Because track files are append-only (`forge registry verify` refuses edits to recorded lines), the broken line can't be repaired once it merges.

## The fix

Before appending, `record` reads the file's last byte. If the file is non-empty and that byte isn't `\n`, it writes a newline first, then the record. Empty and missing files are written as before, and a file that already ends in a newline gets no blank line.

The earlier line keeps its bytes; it only gains the newline that ends it. So the change is still an append:

- `registry.verify` on `main` (the new content starts with the old) accepts it.
- The stricter whole-line rule proposed in PR #129 (an addition after a line with no newline must start with one) also accepts it; without this fix, that rule would refuse every `record` after a lost newline.

## What can move

Only the bytes `forge agents record` writes when the track file lacked its final newline. Scores, gates and the scorecard don't read track files. `forge agents show`, `forge agents compare` and `registry.track` now read such a track instead of crashing.

## Trade-offs and assumptions

- A file ending in a lone `\r` is treated as unterminated and gets `\n`, giving `\r\n`. That is a whole line for both `splitlines` and the append check.
- The fix doesn't make `registry.track` tolerate an already-joined line: that line is merged evidence and stays as recorded. A registry that already has one needs a person to decide what to do with it.
- Two concurrent `record` calls on one file could still interleave; that was true before and the registry is written by one CI job per merge.
