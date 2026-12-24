# Python rules fire for codes the lint selection leaves out

Status: **built**. December 22, 2026. No locked spec changes.

## The bug

`standards/python.yaml` has an active rule, `py.no-print-in-library` (T201, warning), but its lint selection is `E, F, B, I, UP, S`. The Python runner passed only that selection to ruff, so ruff never reported T201 and the rule never fired. A print added to library code scored as if it weren't there.

The other runners already enable every code their standards rules name (ESLint rules, clippy lints, clang-tidy checks). Python was the exception.

Where a repo did make the rule fire (by adding `T20` to its own selection, as `tests/test_trust.py` does), the rule's `paths: ["src/**"]` also took in test files kept under `src/` (`src/pkg/tests/test_x.py`, `src/pkg/conftest.py`), so those got warnings too.

## The fix

1. **Rule paths.** `py.no-print-in-library` now excludes the Python standards' own test paths plus `**/conftest.py`, the same list `py.typed-public-api` uses. Python standards version 0.1.0 → 0.1.1.
2. **Runner.** Before linting, the runner collects the ruff codes active rules name that the selection doesn't cover and passes them with `--extend-select`. Only codes the pinned ruff lists in `ruff rule --all` (and hasn't removed) are added, because ruff refuses to lint at all when asked for a code it doesn't know.
3. **Scope.** A finding for one of those added codes is kept only where a rule naming it applies. Elsewhere (a file a rule excludes, a file outside its `paths`) the code was never part of the check, so it isn't reported.

Codes the repo's own selection already covers are untouched: Forge adds and removes only what it asked for itself.

## What can move

- **Compliance (Python):** a PR that adds `print()` in `src/**` outside tests now gets a `py.no-print-in-library` warning: `rule_warning`, 3 points each, hygiene tier, capped with other hygiene findings (15 by default) and reduced on repeats. Alone that can't take a language below the default `review_below` of 80, but it can with other findings, so the **gate can move from pass to review** in that case.
- **Repos that added `T20` themselves:** prints in tests under `src/` are no longer rule warnings. Ruff still reports them because the repo selected T20, so they show as unruled lint findings (`lint_error`, hygiene). Dropping `T20` from the repo's selection is now safe and removes them.
- **Fingerprints:** the Python standards file changed, so every Python verdict's `standards_sources` hash and fingerprint change.
- **Forge's own PRs:** Forge's commands print to the terminal, so a Forge PR that adds a `print()` under `src/forge/` now gets this warning.

## Trade-offs and assumptions

- With no `select` at all, ruff's own default applies and Forge can't see it, so every rule code is added. A rule code the default already had is then reported only where its rule applies. Forge's defaults always set `select`, so this needs a repo override that clears it.
- One extra `ruff rule --all` call per lint run when some rule code isn't selected (a few milliseconds).
- Exact codes only: compliance matches a finding to a rule by exact code, so a rule naming a prefix (`T20`) never matched anything and still doesn't.
