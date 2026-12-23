# Python tests skipped for a whole module or class

Status: **built**. December 24, 2026.

## Problem

`codemodel._python_tests` decided whether a Python test is skipped from its own
decorators, its `Test*` class's decorators and skip calls inside the test. It missed the
ways pytest and unittest skip tests without touching them:

```text
pytestmark = pytest.mark.skip                       # every test in the module
pytestmark = [pytest.mark.slow, pytest.mark.skipif(...)]
class TestSlow:
    pytestmark = pytest.mark.xfail                  # every test in the class
if sys.platform == "win32":
    pytest.skip("posix only", allow_module_level=True)
@unittest.expectedFailure                           # a failure counts as a pass
```

What users saw:

- **Missed `test-skipped`.** A PR that adds one of these lines turns off every test in
  the file, and Compliance reported nothing: no integrity penalty, no
  `on_test_integrity` gate.
- **False `test-without-assertions` / `assertion-trivial`.** Placeholder tests added to a
  module that is skipped as a whole were checked as if they ran.
- **Trusted tests.** `testrun.trusted_tests` leaves out skipped tests; tests in a skipped
  module were still listed as trusted names for test evidence and mutation testing.
- The MCP `check_tests` tool reports the same integrity findings, so it was wrong the
  same way.

## Change

- After `_python_tests` builds the test list, `_py_with_body_skips` marks as skipped the
  tests of the module, and of each `Test*` class, whose own statements skip them all:
  a statement (also inside `if`/`try`/`with` blocks, not inside functions or classes)
  that assigns `pytestmark` (plain, annotated or `+=`) a mark whose callee names
  `skip`/`xfail`, alone or in a list or tuple, or that calls
  `…skip(..., allow_module_level=True)`. It runs after `_python_tests` rather than
  inside it, so the already complex `_python_tests` stays untouched.
- `expectedFailure` joins `_PY_SKIP_WORDS`, so `@unittest.expectedFailure` counts like
  `@pytest.mark.xfail`, which already did.

Only what a mark names counts, not its arguments, so
`pytestmark = pytest.mark.usefixtures("skip_cache")` doesn't skip anything.

## Trade-offs and assumptions

- A conditional skip (`skipif`, or `pytest.skip` under an `if`) counts as skipped, as a
  `@pytest.mark.skipif` decorator already did. Forge can't evaluate the condition.
- `pytest.skip(...)` at module level without `allow_module_level` is not counted: pytest
  reports that as a collection error, not a skip.
- `pytest.importorskip(...)` and `conftest.py` hooks that skip are not read.
- `pytestmark` in a class that isn't a `Test*` class is ignored, like its tests.
- A test that was already skipped at base doesn't produce a finding when it stays
  skipped, so repos with skipped modules see no new findings until a PR changes them.

## Tests

`tests/test_python_module_skips.py`: 17 cases. 11 fail on `main` (seven module-level
skips, a class `pytestmark`, `expectedFailure`, the missed `test-skipped` finding and the
false `test-without-assertions`); 6 pass on both and guard statements that must not
skip.
