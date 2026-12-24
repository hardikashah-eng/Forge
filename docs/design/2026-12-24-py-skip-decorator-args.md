# Python tests skipped by what a decorator names, not by its arguments

Status: **built**. December 24, 2026.

## Problem

`codemodel._python_tests` marked a Python test as skipped when the text of any of its
decorators, arguments included, contained `skip` or `xfail`. So these ordinary tests
counted as skipped:

```text
@mock.patch("app.cache.skip_warmup")
@pytest.mark.parametrize("mode", ["fast", "skip"])
@mock.patch.object(Loader, "skip_hidden", True)
```

The same held for a test class with such a decorator: every test in it counted as
skipped.

What users saw:

- **False `test-skipped`.** Parametrizing an existing test over a value such as `"skip"`
  (or patching something named `skip_*`) made Compliance report "test X is now skipped"
  and charge the integrity penalty, although the test still runs.
- **Missed `test-without-assertions` and `assertion-trivial`.** A new test with such a
  decorator was treated as skipped, so integrity didn't check it at all.
- **Trusted tests left out.** `testrun.trusted_tests` drops skipped tests, so the same
  tests were missing from the trusted names used by test evidence and mutation testing.
- The MCP `check_tests` tool reports the same integrity findings, so it was wrong the
  same way.

## Change

`skipped_by` now looks only at what each decorator names: the callee of a call
(`pytest.mark.skipif`, `unittest.skip`) or the decorator expression itself when it's
not a call (`pytest.mark.skip`, `skip_on_ci`). The words it looks for are unchanged
(`skip`, `xfail`), so every decorator that skipped a test before still does, including
custom ones such as `@skip_on_ci`.

## Trade-offs and assumptions

- `@pytest.mark.parametrize(..., [pytest.param(1, marks=pytest.mark.skip)])` used to
  mark the whole test as skipped. Now it doesn't, since the other parameter sets still
  run. A test that loses assertions or gains trivial ones is reported in that case too.
- The callee is still matched by substring, as before (`skipif`, `skipUnless`,
  `skip_on_ci`). A callee that merely contains the word, such as a hypothetical
  `@noskip`, still counts as skipped; that's unchanged.
- Module-level `pytestmark = pytest.mark.skip` was not detected before and still isn't.

## Tests

`tests/test_python_skip_decorators.py`: 15 cases. 7 fail on `main` (four decorators
whose arguments mention skip or xfail, a class decorator, and the two integrity
outcomes: a false `test-skipped` and a missed `test-without-assertions`); 8 pass on both
and guard the decorators that must still skip.
