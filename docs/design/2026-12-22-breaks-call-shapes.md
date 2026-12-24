# Breaks: Python signature changes that break calls without removing a name

Status: **built** (bug fix). December 22, 2026.

## The bug

Breaks compared a Python function's base and head signatures on two lists only: parameter
names, and required names. A break was a base name that disappeared, or a required name that
didn't exist at the base. So these changes, each of which breaks an existing call, scored 0
and passed the gate, even with callers in the repo:

| Change | A call that breaks |
|---|---|
| `strict=False` → `strict` (default removed) | `parse("a")` |
| `strict` moved after `*` or `*args` (keyword-only) | `parse("a", True)` |
| `text` moved before `/` (positional-only) | `parse(text="a")` |
| `**options` removed | `parse("a", mode=1)` |
| `*args` removed | `parse("a", True, 1)` |

The spec (`spec/scoring/breaks.v2.md`, locked, unchanged) defines a break as public API that
changes "in a way their callers don't match"; its event table names "a base parameter was
removed, or a new required parameter was added". A parameter that loses its default is a
newly required one, a removed `*args`/`**kwargs` is a removed base parameter, and a parameter
that can no longer be passed the way it could at the base is a change callers don't match.

## The fix

`_signature` now records, per function (with `self`/`cls` left out as before): every named
parameter, the required ones, those that can be passed by position, those that can be passed
by keyword, and the `*args`/`**kwargs` catch-alls. `_incompatible` lists one note per change
that breaks a call that matched the base:

- `removed parameter p`, including `*args` and `**kwargs` (renaming a catch-all is no break);
- `new required parameter p` (new name) or `parameter p is now required` (default removed);
- `parameter p is now keyword-only` / `is now positional-only`.

Changes that only loosen the call stay silent: a new optional parameter, a new default,
keyword-only becoming positional-or-keyword, `self` made positional-only.

Each function still counts as **one** `signature_used` or `signature_unused` event, however
many notes it has, so points and the gate work exactly as the spec says.

## What can move

- **Breaks score and gate** on PRs whose Python changes include one of the five changes
  above: +25 × (0.5 + c) and **block** (or review when declared with `Forge-Breaks:`) when the
  name is used elsewhere, +10 × (0.5 + c) and **review** when it isn't.
- The Breaks item message for a function that already broke can gain notes (for example
  `parameter strict is now required` beside `removed parameter mode`). The event count and
  points for that function don't change.
- Go, Rust, TypeScript and C++ results don't change (that path is separate).

## Trade-offs and limits

- Callers are still found by name, not by call shape: a function whose callers all pass
  `strict` by keyword is still flagged when `strict` becomes keyword-only. That matches how
  the existing removed-parameter event works and keeps the check deterministic.
- Reordering positional parameters, or inserting a new optional one before an existing
  positional one, also breaks positional callers and is still not detected. Follow-up.
- A positional-only parameter that is renamed is still reported as removed, though positional
  callers are unaffected (unchanged behaviour, now a known false positive).
