# Readability naming: count only ruff's naming verdict

Status: **built** (bug fix). December 21, 2026. No locked spec changes.

## The problem

Readability's `naming` signal (pep8-naming findings per 100 changed Python lines, weight 0.30 in `readability.v2`) runs ruff with `--exit-zero --output-format json --select N` and reads its JSON. Two things read wrong:

1. **No verdict read as clean.** When ruff doesn't run (not installed in the scoring environment, a crash), stdout is empty, `proc.stdout or "[]"` turns that into "no findings", and the signal scores a perfect 0 per 100 lines with nothing in `incomplete`. A PR with badly named functions gets the signal's full share of points (30 to 35 of 100). Example on `main`, one 50-line function named `Total`, ruff missing: Readability **96**, naming `0 findings in 50 changed lines`, no incomplete note.
2. **Syntax errors counted as naming findings.** ruff 0.16.9 (the pinned version) reports syntax errors whatever `--select` says, under the code `invalid-syntax`. Readability already lists such a file as "could not be parsed", but also counted each syntax error on a changed line as a naming finding.

## The fix

- With `--exit-zero`, exit 0 means ruff checked the files. Any other exit, output that isn't JSON, or JSON that isn't a list is **no verdict**: `naming check could not run (ruff exited N: <last stderr line>)` goes in `incomplete`, and Python's changed lines don't count toward `naming`. If no other language with a naming convention changed, `naming` is unmeasured and dropped (weights rescaled, as the spec already does when no Python lines change).
- Only findings whose code starts with a selected rule prefix (`naming_rules`, today `N`) count.

## What can move

- Readability scores only where ruff gave no verdict, or where a changed Python file has syntax errors. In the first case the score can only go down or become `n/a`: the dropped signal was at its best value. So the Readability gate can move from PASS to REVIEW, never the other way. In the second case the score can only go up.
- Nothing changes when ruff runs normally on parseable files.

## Trade-offs and assumptions

- A failed naming check makes the signal unmeasured; it doesn't raise the gate. Readability has no `on_check_error` path today, and a gate on tool failure would be a policy change, not a bug fix.
- Prefix matching assumes rule codes in `naming_rules` are ruff prefixes (`N`, `N8`), which is how `--select` reads them.
