# clang-tidy CheckOptions that repeat a key

## Problem

`lintconfig._clang_tidy_settings` turned `.clang-tidy`'s `CheckOptions` into `(key, value)`
pairs and walked them with `sorted(pairs)`. When two pairs share a key, Python compares their
values to break the tie. YAML gives those values types: `value: 25` is an int, `value: '30'`
a string, an empty `value:` is None and `value: {a: 1}` a mapping. Any of these mixed (or two
mappings) raised `TypeError`.

The list form lets a key appear twice, which happens when configs are merged or an option is
overridden further down the file. Such a file didn't come back as `malformed` the way other bad
configs do; `TypeError` isn't `Malformed`, so it escaped `lintconfig.read`, and
`forge propose-standards` and the `propose_standards` MCP tool crashed with a traceback for
every language, not just C++.

## Change

Sort the pairs by key alone (`sorted(pairs, key=lambda pair: pair[0])`). Python's sort is
stable, so pairs that share a key keep the order they have in the file. Nothing else changes:
each pair is still one `Setting`, with the same kind (`complexity`, `naming` or `native`).

## What can move

- `forge propose-standards` and the MCP `propose_standards` tool: a repo whose `.clang-tidy`
  repeats a key with values that don't compare now gets its proposals instead of a crash. The
  repeated key is listed once per value, as `native` (or `complexity` / `naming`, which are
  `native` for C++), as any other option is.
- `LintConfigs.settings` order for a repeated key with comparable values: file order instead of
  value order. `adopt` re-sorts its entries by source, setting and `str(value)`, so the written
  proposal doesn't change for those files.
- No score, gate or Compliance tier reads `CheckOptions`: they stay as they were.

## Trade-offs and assumptions

- Both values stay listed. clang-tidy most likely applies the last one, but this change
  doesn't depend on that. Dropping the earlier value would rest on clang-tidy behaviour Forge
  hasn't checked; listing both shows a reviewer the repeat.
- The fix is the sort key only; the eslintrc `rules` loop and others sort dict items, whose
  keys are unique, so they can't tie on a key.
