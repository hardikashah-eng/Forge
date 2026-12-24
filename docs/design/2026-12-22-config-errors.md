# Unreadable policy or standards files are input errors

Status: **built**. December 22, 2026. Bug fix; no locked spec, score, gate rule or fingerprint changes.

## Problem

`forge score` and `forge check` load `.forge/policy.yaml` and `.forge/standards/<language>.yaml` from the policy revision before scoring. When one of them didn't parse as YAML or didn't fit its schema, Forge printed a pydantic or PyYAML traceback and Python exited **1**, the same status as a gate that reached `--fail-on`. A typo in the policy looked like a blocked PR, and the message never said which file or revision to fix.

Common ways to hit it:

| File content | Before | After |
|---|---|---|
| `dimensions: {risk: {informatonal: true}}` | traceback, exit 1 | `dimensions.risk.informatonal: unknown key`, exit 2 |
| `gate: [review_below` | traceback, exit 1 | `not valid YAML at line 2, column 1: …`, exit 2 |
| `toolchain: {python: 3.10}` (unquoted) | traceback, exit 1 | `toolchain.python: 3.1 is a number, not text; quote it (YAML reads 3.10 as the number 3.1)`, exit 2 |
| `enabled: sometimes` | traceback, exit 1 | `dimensions.risk.enabled: Input should be a valid boolean… (got 'sometimes')`, exit 2 |

Exit 2 is what `forge score` and `forge check` already return for an input they can't use (a revision git can't resolve).

## Design

- `forge/configerror.py` (new): `ConfigError(ValueError)`, and `reading(path, revision)`, a context manager that turns a `yaml.YAMLError` or pydantic `ValidationError` raised inside it into a `ConfigError`. The message names the file, the first 12 characters of the policy revision, one line per problem with its dotted field path, and says the file is read from the policy revision (the target branch unless `--policy-ref`), because fixing it in the PR alone doesn't help.
- `context.open_context` wraps its policy load and each standards load in `reading(...)`.
- `cli._score` and the `forge check` path catch `ConfigError` next to `GitError`: message on stderr, nothing on stdout, exit 2.

## Trade-offs and assumptions

- `ConfigError` subclasses `ValueError`, like pydantic's `ValidationError`, so code that already caught `ValueError` around scoring behaves the same.
- The unquoted-number hint can't show what was typed: YAML has already turned `3.10` into `3.1`. The message says what Forge received and why.
- A standards problem is attributed to the repo's override file. The shipped defaults are validated by the test suite, so in practice only the override can be wrong.
- Validation stays as strict as it was: nothing that loaded before is refused now, and nothing refused before loads now. Only the message and exit status change.
- `context.py` gets one import line and two `with` wrappers, placed away from the lines open PRs edit.

## Limits and follow-ups

- `forge explain`, `forge changeset` and the commands under `forge/commands/` that open a context still let `ConfigError` escape as a traceback (exit 1). `forge explain` is being given an input-error wrapper in an open PR; adding `ConfigError` there is a one-line follow-up once it merges.
- A standards override whose top level is a list or a string isn't a mapping, and is silently ignored by `standards._merge` rather than refused. Left for a change to `standards.py` once the open policy-packs PR that edits `load()` lands.
- The MCP server's direct `standards.load` calls are unchanged.
