# Custom dimension params a collector can't use

Status: **built**. December 24, 2026.

## Problem

A custom dimension file (`.forge/dimensions/*.yaml`) is validated by pydantic for its shape, but each signal's `params` is a free-form mapping that only its collector reads, at score time. A value the collector can't use got through `forge dimensions check` (exit 0) and then either:

- **crashed every `forge score`**, including `--only` runs for other dimensions, because `custom_dimensions.run_all` always runs: `collector: pattern` without `pattern` raised `KeyError`, an invalid regex raised `re.error`, `history` with `days: forever` raised `ValueError`, `file_present` with `when_changed` as a list raised `AttributeError`, and penalty `points: ten` raised `ValueError`. No scorecard was posted for any PR until someone fixed the policy on the target branch; or
- **quietly measured something else**: an unknown `metric` (`bugfixes`, `file`) fell through to churn or lines, `source: commits` (a string) became a set of letters so nothing was ever traced, `require_changed: "docs/**"` became one glob per character, and negative `points` raised the score above 100.

## Change

`custom_dimensions.param_problems(spec)` checks, for each built collector, exactly the params that collector reads, the way it reads them:

| Collector | Checked |
|---|---|
| `pattern` | `pattern` present and a valid regex |
| `requirement_ids` | `pattern` (if given) a valid regex, not null; `source` a list of `commits`, `code_comments`, `pr_description` |
| `history` | `metric` one of `churn`, `bugfix`, `reverts`; `days` converts with `int()` |
| `diff_stats` | `metric` one of `lines`, `files` |
| `file_present` | `when_changed` a mapping, its `profile_min_criticality` converts with `float()`; `require_changed` a list of strings |
| any, with `method: penalty` | `points` converts like `_penalty` converts it, and isn't negative |

`custom_dimensions.load` reports each problem against the file (`<file>: signal <id>: params.<key> …`) and skips the file, the same path a file that doesn't parse takes. So `forge dimensions check` exits 1 and names the key, and `forge score` fails closed with the policy's `on_check_error` on the `custom_dimensions` row instead of a traceback.

Unknown keys stay allowed (the shipped ISO 26262 example uses `per:`), and collectors that aren't built yet are still reported when scored, as before.

## Trade-offs and assumptions

- A file with unusable params now blocks every PR (default `on_check_error: block`) until fixed, like a file that doesn't parse. Before, it crashed every PR, so no working setup gets worse; one that quietly measured the wrong thing does start to block.
- The checks mirror the collectors' conversions (`int()`, `float()`, `Fraction(str())`), so values that work today keep working (`days: "90"`, `points: 2.5`).
- Like a parse error, the check applies to every file in the directory, including `status: proposed` ones.
- The checks live next to `COLLECTORS`; a new collector should add its entry to `PARAM_CHECKS`.
