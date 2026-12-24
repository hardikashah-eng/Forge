# Changed paths with non-ASCII or special characters are checked

Status: **built**. December 21, 2026. Bug fix; no locked spec changes.

## The bug

`gitutil.changed_files` and `gitutil.deleted_files` read `git diff --name-only` line by line. With git's default `core.quotePath=true`, git C-quotes any path that holds a byte above 0x7F, a double quote, a backslash or a control character. `src/pkg/calç.py` came back as the literal string `"src/pkg/cal\303\247.py"`, quotes included.

That string ends in `.py"`, so it matched no language's globs and didn't look like code either. The file was neither scored nor counted as unscored. A PR whose only change was `return eval(expr)` in `calc.py` was blocked; the same change in `calç.py` passed with "no code files changed, so there is nothing to score". Every consumer of the two lists saw the wrong names: Compliance, the test-bypass detector, the MCP server's changed-file list and drift.

## The fix

Both functions now run `git diff -z` and split on NUL. `-z` turns off quoting, so paths come back as they are on disk. The shared helper `_paths` is private; the two public functions keep their names, signatures and sort order.

## Tests

`tests/test_changed_paths.py`:

- changed and deleted lists for six names (plain, space, accented, double quote, backslash, CJK) equal the on-disk paths;
- end to end, a Python file named `calç.py` is in Compliance's scored files.

Both fail on `main`.

## Trade-offs and assumptions

- Paths are decoded with Python's default text decoding, as before. A file name that isn't valid UTF-8 on a UTF-8 system would still raise rather than be checked; that's rare and fails loudly, not open.
- Only `gitutil` changes. Other modules that call `git diff --name-only` or `--numstat` directly (`backtest`, `baseline`, `outcomes`, `qualify`, `profiling`) have the same quoting, but they feed history statistics, not the gate. They are follow-ups.
