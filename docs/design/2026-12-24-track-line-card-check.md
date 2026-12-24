# `forge agent record`: refuse a file that isn't a scorecard

Status: **built** (bug fix). December 24, 2026.

## The bug

`registry.track_line` (used by `forge agent record`) read the scorecard JSON with no checks:

- a card that is not a JSON object (`[]`, `"x"`, `3`, `null`) crashed with `AttributeError`;
- `dimensions` that is not a list (`"risk"`, `null`, an object) crashed with `TypeError`;
- a dimension that is not an object, or has no `id`, crashed with `TypeError` or `KeyError`;
- a missing scorecard or effort file crashed with `FileNotFoundError`.

Each was a Python traceback, because `cli_agents.run` reports only `RegistryError`,
`SuiteError` and `ValueError`. Worse, a JSON object that is not a scorecard at all, such as
the effort JSON passed as `--scorecard` by mistake, was appended silently as a line with
`gate: null` and no scores. The track record is append-only (`forge registry verify` refuses
a removed line), so that line could not be taken back, and `forge agent show` and
`forge agent compare` count gates from it.

## The fix

`track_line` now reads the card through a private `_scorecard(path)` check in
`registry.py`. A card must be a JSON object with a gate of `pass`, `review` or `block`;
`dimensions`, when present, must be a list of objects each with a string `id`. Anything else
raises `RegistryError` naming the file and the problem, so the CLI prints `forge: ...` and
exits 2, and nothing is appended. A file that can't be read or parsed (card or effort) is a
`RegistryError` too. A card without `dimensions` is still accepted (scores `{}`), as before.

## Why refuse rather than skip

Skipping bad dimensions and recording the rest would still write a line the registry can
never remove, built from a file the caller probably didn't mean to pass. Refusing costs one
rerun with the right file. A post-merge job that calls `forge agent record` now fails
visibly (exit 2) instead of crashing or writing a wrong line.

## What can change

- `forge agent record`: malformed cards exit 2 with a message instead of a traceback; a card
  with no valid gate (previously recorded with `gate: null`) is now refused.
- Nothing in `forge score`, the dimensions, the gate, `forge post` or the registry's
  `check` and `verify` changes. Valid `forge score --json` cards produce the same line.
