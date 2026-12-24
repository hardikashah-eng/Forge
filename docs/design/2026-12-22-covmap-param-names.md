# Coverage-map names for parameters that hold `::`

Status: **built** (bug fix to the per-test coverage map, backlog FRG-06a). December 22, 2026.

No locked spec changes. No dimension score or gate rule reads the coverage map or mutation evidence, so scores and gates are unchanged. What changes is the coverage map's test names and what `forge mutate --select coverage` does with them.

## Problem

`covmap.name_of` turns a pytest node id into the name test evidence uses for the same test, so the map's tests can be matched with the runner's results. It split the node id on `::` first and stripped the parameter part afterwards. A parameter id that holds `::` (`test_x[std::vector]`, `test_y[ns::T]`, common when tests are parametrized with C++ or Rust paths, or with `module::name` strings) was cut in the middle:

```text
covmap.name_of("tests/test_a.py::test_x[std::vector]")    -> "vector]"        (want "test_x")
covmap.name_of("tests/test_a.py::TestA::test_y[ns::T]")   -> "T]"             (want "TestA.test_y")
```

Test evidence (`testrun._junit` then `testrun.normalize`) strips the parameter part first and gets the right name, so the two disagreed. Effects:

- `CoverageMap.unmapped` listed such tests as "reported by the runner, no record", and `tests[].name` held the fragment.
- `forge mutate --select coverage`: when no other parameter of the same test gave the right name, the map was refused ("N passing test(s) missing from the coverage map") and every mutant ran the whole suite. When another parameter did (`test_x[1]` beside `test_x[a::b]`), the map was used, but a mutant covered only by the `a::b` case mapped to the name `b]`, which isn't in the oracle, so it was marked **survived without running**: a false survivor.

## Fix

Remove the parameter part before splitting. Class and function names are Python identifiers, so the first `[` after the file part (everything before the first `::`) starts the parameter part; the file part may hold brackets of its own and is left alone. This also handles nested and unbalanced brackets in parameters (`test_x[[1, 2]]`, `test_x[]]`). The rest of `name_of` (the `Class.test` spelling, `testrun.normalize`) is unchanged.

## Tests

`tests/test_covmap_param_names.py`: for each node id, `name_of` equals the name test evidence gives pytest's junit record for it; names without such parameters are unchanged; and `covmap.fill` leaves `unmapped` empty for those tests. The `::` cases fail on `main`.

## What can change

- Coverage maps of suites with such parameters: `tests[].name`, `unmapped` and therefore the map's `fingerprint` (the `forge coverage-map` output and the `coverage_map` MCP tool).
- `forge mutate --select coverage` on those suites: the map may now be accepted where it was refused (`test_selection` becomes `coverage`, `selection_reason` empty), and mutants that were false survivors now run their covering tests, so `killed`/`survived` counts can move.
- Suites without `::` in parameter ids get identical maps.

## Trade-offs and assumptions

- Assumes pytest node ids `path::[Class::...]function[params]` with identifier class and function names. A plugin that makes items with `[` in their names would now lose the part after it; such names didn't match test evidence before either (`normalize` strips from the first `[` too).
- Assumes the file part holds no `::`. Pytest's own ids can't, as `::` separates the path.
