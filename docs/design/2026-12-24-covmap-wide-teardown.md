# Coverage map: wide fixtures' teardown goes to the session record

Status: **bug fix**. December 24, 2026.

## The bug

Forge's pytest plugin (`src/forge/_covmap_plugin.py`) records, per test, which lines of the tree run. Its docstring says lines that run outside any one test, including fixtures wider than one test, go to the session record, because a change to them can affect any test.

That held for a wide fixture's **setup** only. The plugin switched to the session record around `pytest_fixture_setup`, but pytest runs a module-, class-, package- or session-scoped fixture's **teardown** (the code after `yield`, or a finalizer added with `request.addfinalizer`) during the teardown of the last test that uses it. So those lines were charged to that one test.

What it changed:

- `forge mutate` with coverage selection: a mutant in code that runs only in a wide fixture's teardown ran only the last test of the module instead of the whole suite. A mutant that only a later module's test can catch (a leaked counter, a resource not closed) was reported as **survived**, though the whole suite kills it. The mutation score was too low, and the result disagreed with `--select full`.
- `forge coverage-map`: the per-test lines of the last test held teardown lines it never ran, `shared` missed them, and `runs_outside_tests` answered no for them. `changed_executed` counted those lines as executed by a test; the lines that a wide fixture's setup runs were already left out of that count, so now teardown and setup count the same way.

No scorecard dimension reads the coverage map, so no score or gate changes directly.

## The fix

In `pytest_fixture_setup`, for a wide fixture, the plugin adds two finalizers to the fixture: one before pytest's own setup (so it runs after the fixture's teardown: back to the test's lines) and one after it (so it runs before the teardown: switch to the session record). pytest runs a fixture's finalizers last-added first, so the pair wraps every teardown step of that fixture, whichever test triggers it. The pair is added even when setup fails, so the switches stay balanced.

## Trade-offs and assumptions

- It relies on `FixtureDef.addfinalizer` and on finalizers running last-added first. Both have held in pytest for many years, and the plugin already depends on `pytest_fixture_setup`.
- A function that both a test body and a wide teardown call still counts for that test; only the teardown's own runs move.
- `changed_executed` can go down for PRs that change teardown-only code. That is the same treatment setup code already had.
