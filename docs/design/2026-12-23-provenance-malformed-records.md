# Provenance: skip a wrong-typed Agent Trace record instead of crashing the scorecard

Status: **built**. December 23, 2026. Bug fix; no spec, score or gate change.

## Problem

`forge score --provenance` (and `--agent-trace`, and the `provenance_report` MCP tool) reads
attribution that other tools write: Agent Trace JSON files and git notes under
`refs/notes/agent-trace` and `refs/notes/ai`. Invalid JSON was already reported as a
problem line. JSON that parses but has a field of the wrong type was not: on `main`, each of
these raised out of `forge score` with a traceback and exit code 1, after the scorecard was
already computed:

| Record field | Error on main |
|---|---|
| `"tool": "claude-code"` (a string, not `{"name": …}`) | `AttributeError` |
| `"contributor": "ai"` | `AttributeError` |
| `"vcs": "abc123"` (file records) | `AttributeError` |
| `"files"` an object, or a list of strings; `"ranges"` a list of numbers | `AttributeError` |
| `"start_line": "2a"`, `null`, a list, or `1e400` | `ValueError`, `TypeError`, `OverflowError` |
| Git AI metadata: `"prompts"` a list, a prompt or `agent_id` a string | `AttributeError` |

Exit 1 is also what `forge score` returns when the gate blocks, so a malformed note pushed by
any tool made a passing PR look blocked, and the MCP tool returned an error instead of a
report.

## Change

`src/forge/provenance.py` only.

- Agent Trace records are parsed by `_trace_spans`, which checks each field's type through
  three small helpers (`_obj`, `_objs`, `_line`) and raises a private `_Malformed` naming
  the field.
- `add_agent_trace` collects all spans of a record first. If any field is wrong it adds
  nothing from that record and appends `"<origin>: skipped an Agent Trace record (<field>
  isn't …)"` to `problems`. `origin` is a new optional keyword (default `"record"`); callers
  pass the file name or `note on <commit>`, the same labels the invalid-JSON problems use.
- Git AI metadata of the wrong shape is ignored per prompt, so those spans keep the plain
  `git-ai` label they already got when metadata was missing.

Values that worked before still work the same way: missing or empty fields, numeric strings
for line numbers (`int()` still reads them), unknown contributor types (still `unknown`).

## Trade-offs and assumptions

- **Whole record, not partial.** One bad range skips the whole record, so its lines read
  *unknown*. Keeping the good ranges would attribute more lines, but would credit a record
  whose writer is evidently off-spec. Provenance's rule is "never guess", so the
  conservative choice wins; the problem line says what was skipped.
- **A string contributor is not read as its type.** `"contributor": "ai"` probably means
  `{"type": "ai"}`, but the spec says object and Forge doesn't guess.
- **The bad value isn't echoed.** The problem names the field, not its value, so a
  record can't put arbitrary text into the PR comment.

## What can change

Only the Provenance section (shown, never scored, not in the fingerprint): inputs that used
to crash now produce the section with a problem line. No dimension score, gate, fingerprint
or exit code changes for inputs that worked before.

## Tests

`tests/test_provenance_malformed.py`: 15 cases; 14 fail on `main` (all by raising), and
the control (a valid record reads as before) passes on both.
