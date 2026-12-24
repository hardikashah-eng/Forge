# Coverage thresholds compared place by place

Status: **built**. December 24, 2026. Bug fix in `src/forge/bypass.py`; no spec, score weight or gate rule changes.

## The bug

`coverage-threshold-lowered` read every threshold in a config file into a dict keyed by its name (`target`, `lines`, `fail_under`, `--cov-fail-under`) with `setdefault`, so only the **first** threshold of each name was compared. Any later one was invisible:

- `codecov.yml` with `coverage.status.project…target: 80%` and `coverage.status.patch…target: 90%`: lowering the patch target to 10%, or deleting it, gave no finding and the Compliance gate passed.
- Jest's `coverageThreshold` with `global.lines` and a per-path `'./src/core/'.lines`: lowering the per-path one gave no finding.
- A Makefile or workflow with two `--cov-fail-under` commands: only the first was checked.

## The fix

Each threshold is keyed by **where it sits** plus its name, and base and head are compared key by key:

| File type | Where it sits |
|---|---|
| `.yml` / `.yaml` (codecov, workflows) | the enclosing mapping keys, read from indentation (`coverage.status.patch.default.target`) |
| `.toml` / `.ini` / `.cfg` / `.coveragerc` | the last `[section]` header (`tool.coverage.report.fail_under`) |
| `.js` / `.ts` / `.json` (Jest, Vitest, `package.json`) | the keys of the open `{` objects (`coverageThreshold['./src/core/'].lines`) |
| anything else (Makefile) | nothing; repeats are numbered |

Repeats at the same place get `#2`, `#3`… in file order. A base threshold whose key is gone from the head is first paired with an unmatched head threshold of the same name, in file order, so moving a threshold (adding a `default:` level, renaming a section) is compared by value rather than reported as removed. Only when no such counterpart exists is it reported as removed.

The finding's line is now the threshold's own line in the head, not the first line containing its name, and its message names the full place, for example `coverage threshold coverage.status.patch.default.target lowered from 90 to 10`.

## What can move

- **Compliance `test_bypass` findings and the gate**: PRs that lower or remove a threshold other than the first of its name now get a `coverage-threshold-lowered` finding (40-point penalty, **block** unless declared with `Forge-Test-Change:`). PRs main already flagged stay flagged.
- **Finding messages and line numbers** for coverage findings change (path-qualified name; exact line). Codes are unchanged.
- Nothing else: no other detector, dimension or spec is touched.

## Trade-offs and limits

- These are light text readers, not YAML/TOML/JS parsers (Forge adds no dependency and runs nothing). Flow-style YAML on one line, `/* */` comments containing braces, and computed JS keys fall back to the coarser place; repeats there are still told apart by number.
- Inserting a new threshold *before* an existing one at the same place shifts the numbering and can pair the new value with the old one. Main had the same behaviour for the first occurrence, so this is no new false positive class.
- Swapping two thresholds' values between places (project down, patch up) is now caught; main missed it.
