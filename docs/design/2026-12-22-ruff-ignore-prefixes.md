# Ruff ignore prefixes stop at the linter's name

## Problem

Compliance runs ruff with Forge's `select` only and then drops `lint` findings whose code the
repo's adopted `checks.lint.ignore` covers (`lintignore.apply`). For ruff, "covers" was
`code.startswith(entry)`. Ruff doesn't read selectors that way: `E` is pycodestyle's errors,
`ERA` is eradicate, and `ignore = ["E"]` leaves `ERA001` on. A repo with
`select = ["ALL"]` and `ignore = ["A", "D", "PT"]` had Forge drop every `ASYNC`, `ARG`, `ANN`,
`DTZ`, `DJ`, `DOC` and `PTH` finding, which ruff itself reports. `ALL` also dropped ruff's
syntax errors (`invalid-syntax`), which no ruff ignore switches off.

Checked against ruff 0.16.9: `ruff check --isolated --select E,ERA,ARG,PTH --ignore E,A,PT`
still reports `ERA001`, `ARG001` and `PTH118`; `--ignore ALL` still reports `invalid-syntax`.

## Change

`lintignore.covers(entry, code, "ruff")`:

1. A code that isn't a ruff rule code (letters, then digits) is never covered. That keeps
   `invalid-syntax` and Forge's own `syntax` fallback.
2. `ALL` covers every rule code.
3. Otherwise the code must start with the entry, and the next character must not be a letter,
   because a letter there means another linter (`E` / `ERA001`). Pylint is the one linter whose
   codes carry a category letter after its name, so `PL` covers `PLR0913`.

`C` and `T` (ruff's grouped selectors for `C4`+`C90` and `T10`+`T20`) fall out of rule 3. Other
tools keep exact names and globs. The public signature is unchanged.

## What can move

Only the Compliance dimension's lint findings for Python, and only for repos whose standards set
`checks.lint.ignore` with a short prefix that another linter's name starts with, while `select`
reaches that other linter. Those findings are now kept, so Compliance can report more new lint
findings and its gate can fail where it passed. Nothing is dropped that was kept before.

## Trade-offs and assumptions

- The pylint exception is written by hand. A future ruff linter with category letters after its
  name would need the same entry; until then its codes are kept (the strict side).
- Ruff also resolves `select` and `ignore` by specificity (`select = ["E501"]` with
  `ignore = ["E"]` keeps `E501`). Forge's filter doesn't model that yet; it's a separate change.
- `adopt.py` judges proposals with the same `startswith` reading. There it only makes a proposal
  more cautious (a wider tier estimate), so it's left for a follow-up.
