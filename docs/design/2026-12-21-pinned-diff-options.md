# Pinned `git diff` options for score-feeding patches

Status: **built**. December 21, 2026. Bug fix; no spec under `spec/scoring/` changes.

## Problem

Every line-based score reads the changed lines of a file from `Context.line_changes`, which parsed the output of a plain `git diff --no-renames -U0`. Provenance reads `+++ b/<path>` and hunk headers from a similar call. Neither pinned the options that change patch text, so the developer's git config and environment changed the result:

| Setting (config or environment) | What the patch looked like | Effect on main |
|---|---|---|
| `color.diff=always`, `color.ui=always` | escape codes before every `@@` | no changed lines: Risk, Complexity, Readability, Reusability and Scope went `n/a` |
| `diff.external`, `GIT_EXTERNAL_DIFF` | the external tool's output | no changed lines |
| `diff.<driver>.textconv` with a local attribute | the filtered text | changes hidden or moved |
| `diff.interHunkContext=N` | nearby hunks merged | unchanged lines between hunks counted as changed |
| `GIT_DIFF_OPTS=--unified=N` | overrides `-U0` | every context line counted as changed |
| `diff.algorithm=histogram` / `patience` | different hunk boundaries | different changed lines |
| `diff.noprefix=true` | `+++ f.py` | Provenance found no added lines |
| `core.quotePath` | `+++ "b/caf\303\251.py"` vs `+++ b/café.py` | Provenance skipped or counted non-ASCII files depending on config |
| non-UTF-8 file content under a strict locale | `UnicodeDecodeError` | scoring crashed |

Reproduced with a two-commit repo: `forge score --json` on main gives `complexity 50, readability 98, reusability 44, scope 100, risk 4` by default and `None` for all five with `GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=color.diff GIT_CONFIG_VALUE_0=always`. A laptop and CI scoring the same PR disagree.

## Design

A small module, `forge.gitdiff`, owns the command line for patch-text readers:

- `GIT_OPTIONS`: `-c core.quotePath=false`.
- `DIFF_OPTIONS`: `--no-ext-diff --no-textconv --no-color --no-relative --src-prefix=a/ --dst-prefix=b/ --diff-algorithm=myers --indent-heuristic --inter-hunk-context=0 --submodule=short`. Each is git's documented default, so a machine with no diff config scores exactly as before.
- `environment()`: the process environment without `GIT_DIFF_OPTS` and `GIT_EXTERNAL_DIFF` (`GIT_DIFF_OPTS` has no command-line override).
- `patch(repo, *args)`: runs it, decodes UTF-8 with replacement, raises `CalledProcessError` like the code it replaces.

`Context.line_changes` and `provenance._added_lines` call `gitdiff.patch`; their parsers are unchanged. The module imports nothing from Forge, so no import cycle.

## Which scores can move

Only for someone whose git config or environment had one of the settings above. With git's defaults, every score, the scorecard fingerprint and every test on main are unchanged. Affected readers of `line_changes`: Risk, Scope, Complexity, Readability, Reusability, Maintainability, Security's added-line filter, custom dimensions, mutation targets. Provenance (shown, not scored) changes for `diff.noprefix` users and now counts files with non-ASCII names for everyone.

## Trade-offs and assumptions

- **Pin to defaults, not to "better" values.** Myers and the indent heuristic keep CI's current results; a different algorithm would be a scoring change and belongs in a spec.
- **`core.quotePath=false` is the one pin that changes default behaviour**, and only for Provenance: non-ASCII file names now count instead of being skipped. Names with tabs, quotes, backslashes or newlines are still quoted by git and still skipped.
- **Repo attributes still apply.** A committed `.gitattributes` with `-diff` or `binary` makes git print "Binary files differ" on every machine alike; that is repository config, the same in CI, so it is left alone. A machine-local `-diff` in `.git/info/attributes` or `core.attributesFile` still hides hunks; there is no diff option for it short of `--text`, which would turn real binaries into line hunks.
- **Git 2.28 or later** for `--no-relative`; CI runners and current distributions are well past it.

## Left out, and follow-ups

Not touched because open PRs edit those lines:

- `outcomes.py` hunk reader for SZZ labels (`diff -U0 -w --no-color`, #47, #55, #72) and its `git blame` calls.
- `qualify.py` `diff --binary` patch export (#72): `diff.noprefix` or an external diff would make the exported patch unappliable.
- `--name-only` and `--numstat` listings (#71, #73): colour didn't change them in testing; #73 pins rename detection, and `diff.ignoreSubmodules` deserves the same treatment once those PRs merge.
- `git blame` in Provenance reads `blame.ignoreRevsFile` and similar from config.

Once those merge, each can switch to `gitdiff.patch` (or reuse `gitdiff.DIFF_OPTIONS`) in a one-line change.

## Tests

`tests/test_pinned_diff.py` scores the same commits under each setting through `GIT_CONFIG_COUNT`/`GIT_CONFIG_KEY_n`/`GIT_CONFIG_VALUE_n` and environment variables. 13 of its 23 cases fail on main; the rest pin behaviour that main already gets right.
