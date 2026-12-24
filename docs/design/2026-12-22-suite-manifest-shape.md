# Suite manifests of the wrong shape fail as SuiteError

Status: **built** (bug fix). December 22, 2026.

No locked spec changes. No dimension, score, tier or gate rule changes.

## Problem

`suite.load` read `suite.yaml` and spread it into a dict with `{**data, "path": directory}`. When the file's top level was a list or a scalar (a string, a number, `true`), that spread raised `TypeError: '<type>' object is not a mapping`. A file that is not valid YAML raised `yaml.YAMLError`. Neither is a `ValueError`, so neither was caught by the `(RegistryError, SuiteError, ValueError)` handler in `forge agent …` / `forge suite …`: `forge suite show DIR` and `forge agent qualify --suite DIR` ended in a Python traceback instead of `forge: <reason>` and exit code 2. The `agent_qualify` MCP tool surfaced the same raw `TypeError`.

## Fix

A private helper `suite._manifest(path)` reads `suite.yaml` and returns its top-level mapping:

- an empty file is `{}`, as before (it then fails validation on the missing `name`, as before);
- invalid YAML raises `SuiteError("<dir>/suite.yaml: not valid YAML: …")`;
- any other non-mapping top level raises `SuiteError("<dir>/suite.yaml: the top level must be a mapping, not a <type>")`.

`suite.load` calls it in place of the inline `yaml.safe_load(...) or {}`. Everything after that line is unchanged.

## What could change

- CLI: `forge suite show` and `forge agent qualify` print `forge: …` and exit 2 for these manifests, instead of a traceback (exit 1).
- MCP: `agent_qualify` raises `SuiteError` (a `ValueError`) with the message above instead of `TypeError` / `yaml.YAMLError`.
- Falsy non-mapping top levels (`false`, `0`, `[]`, `""` as a quoted string) used to be coerced to `{}` by `or {}` and then failed pydantic validation (a `ValueError`, already caught). They now fail earlier as `SuiteError` with a clearer message. Both are caught by the same handler.
- No qualification report, pass rate, fingerprint, scorecard, registry entry or gate result changes: a suite that loaded before loads the same way now.

## Tests

`tests/test_suite_manifest.py`, 8 tests. On `main` 6 of them fail (four non-mapping top levels, invalid YAML, the `forge suite show` exit code); the 2 that pin unchanged behaviour (empty manifest, valid manifest) pass on both.
