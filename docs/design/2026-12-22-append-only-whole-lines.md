# Append-only files gain whole lines only

Status: **built** (bug fix). December 22, 2026.

Nothing here changes a locked spec, a score or the scorecard. It tightens `immutable.changed_locked_files`, the check behind `forge registry verify` and `forge suite verify`.

## Problem

`changed_locked_files` lets files marked `may_append` (the registry's `track/<agent>.jsonl` records and `allowed_signers`) grow at the end. It checked that with `now.startswith(before)` on text read from `git show`. Three things slipped through or went wrong:

1. **The last line could be extended in place.** When the recorded file doesn't end in a newline, `{"pr": 1, "score": 10}` → `{"pr": 1, "score": 10}5` starts with the old text, so it passed, though it rewrote a recorded score from 10 to 105.
2. **Line endings were normalised before comparing.** `git show` was read in text mode, which turns `\r\n` into `\n`, so changing the ending of a recorded line passed too. A file that isn't UTF-8 would have raised `UnicodeDecodeError` instead.
3. **Non-ASCII file names looked deleted.** `git ls-tree` without `-z` quotes such names (`"track/caf\303\251.jsonl"`), and the quoted name then fails `rev-parse` at head, so an untouched file was reported as `was deleted` (and an edited one under the wrong name and reason). This fails closed but blocks honest PRs. git 2.43 still quotes `%(path)` under `--format` even with `-z`, so the fix reads the default `-z` records instead.

## Fix

- `git ls-tree -r -z` with the default `<mode> <type> <object>\t<path>` records; names decoded with `os.fsdecode`, so they round-trip to later git calls unchanged.
- Blobs read as bytes with `git cat-file blob <id>`, using the object ids already in hand, so nothing is re-encoded.
- A new private `_appends_only(before, now)` accepts a change only when `now` starts with `before` and either `before` is empty, ends in `\n`, or the added text starts with `\n` or `\r\n`. So every recorded line stays byte-identical as a full line.

## What can change

- `forge registry verify` (the registry's own CI and the gate's registry step) and `forge suite verify` now **reject** a PR that extends the last line of an append-only file that had no trailing newline, or that changes a recorded line's ending.
- They **stop rejecting** untouched or properly appended files with non-ASCII names, and name an edited one by its real path.
- No score, dimension, gate threshold or scorecard field moves.

## Trade-offs and assumptions

- A legitimate append to a file without a trailing newline must start with a newline. `registry.record` always writes one, so only hand edits are affected.
- Mixed endings are allowed in what's added (`\r\n` after a file that used `\n`); only recorded bytes are locked.
- `spec.verify_immutable` has the same quoting problem but is left alone: spec ids are ASCII by convention and an open PR is changing that function.

## Tests

`tests/test_immutable_append.py`: four cases fail on `main` (extended last line, changed line ending, non-ASCII track file, non-ASCII suite file) and two guard ordinary appends.
