"""Forge's pytest plugin: per-test coverage and test selection (backlog FRG-06a).

Forge copies this file next to a test run and loads it with ``PYTEST_PLUGINS``. It runs
*inside* the PR's test process, on whatever Python that process uses (3.8 or later), so
it uses only the standard library and pytest, and Forge never imports it.

Environment:

``FORGE_COVMAP_OUT``
    JSON-lines file to append to: one record per test as it finishes, then one for the
    session. A run that is killed leaves the records of the tests that finished.
``FORGE_COVMAP_ROOT``
    The tree whose files are recorded. Without it nothing is traced (selection only).
``FORGE_COVMAP_SELECT``
    A JSON list of node ids: every other collected test is deselected.
``FORGE_COVMAP_TRACER``
    ``settrace`` forces the fallback tracer (used by Forge's own tests).

Lines are attributed to the test running when they execute, from its setup to its
teardown. Lines that run outside any test (imports, collection, the setup and teardown of
fixtures wider than one test) go to the session record, because a change to them can
affect any test.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from collections.abc import Iterator
from types import CodeType, FrameType
from typing import Any

import pytest

# Audit events that start another process: its lines can't be traced from here.
_SPAWN = frozenset({"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn",
                    "os.spawn", "os.fork", "os.forkpty", "pty.spawn"})  # fmt: skip
_RANK = {"passed": 0, "skipped": 1, "failed": 2}
_TOOL_IDS = (3, 4, 1, 2, 5)  # unnamed ids first, to stay clear of debuggers and coverage.py


class _Recorder:
    """Which lines of the tree run, in which context (a test, or the shared session)."""

    def __init__(self, root: str, force_settrace: bool) -> None:
        self.prefix = os.path.realpath(root) + os.sep
        self.venv = self.prefix + ".forge-venv" + os.sep
        self.rel: dict[str, str | None] = {}  # co_filename -> path in the tree, or None
        self.local: dict[CodeType, Any] = {}  # settrace: code -> its line tracer, or None
        self.shared: dict[str, set[int]] = {}
        self.current = self.shared
        self.stack: list[dict[str, set[int]]] = []
        self.spawned = False  # by the current test
        self.spawned_outside = False  # outside any test: tests may share that process
        self.tool: int | None = None
        self.lost = False  # another tool replaced the settrace tracer: lines are missing
        self.tracer = self._start(force_settrace)

    # ── tracing ──

    def _path(self, filename: str) -> str | None:
        try:
            return self.rel[filename]
        except KeyError:
            pass
        real = os.path.realpath(filename) if filename and filename[0] != "<" else ""
        keep = real.startswith(self.prefix) and not real.startswith(self.venv)
        rel = real[len(self.prefix) :].replace(os.sep, "/") if keep else None
        if rel is not None and "/site-packages/" in "/" + rel:
            rel = None
        self.rel[filename] = rel
        return rel

    def _start(self, force_settrace: bool) -> str:
        monitoring = getattr(sys, "monitoring", None)
        if monitoring is not None and not force_settrace:
            for tool in _TOOL_IDS:
                try:
                    monitoring.use_tool_id(tool, "forge-covmap")
                except ValueError:
                    continue
                self.tool = tool
                events = monitoring.events
                monitoring.register_callback(tool, events.LINE, self._line)
                monitoring.register_callback(tool, events.PY_START, self._start_code)
                monitoring.set_events(tool, events.LINE | events.PY_START)
                return "sys.monitoring"
        sys.settrace(self._global)
        threading.settrace(self._global)
        return "settrace"

    def _line(self, code: CodeType, line: int) -> Any:
        rel = self._path(code.co_filename)
        if rel is not None:
            self.current.setdefault(rel, set()).add(line)
        # Once per location per context; ``_switch`` turns the events back on.
        return sys.monitoring.DISABLE

    def _start_code(self, code: CodeType, offset: int) -> Any:
        # On Forge's own suite some one-line lambdas (pydantic default factories) got no
        # LINE event, while settrace always reports their line: record it when a lambda
        # starts, so both tracers agree. Other code needs no start event.
        if code.co_name == "<lambda>":
            self._line(code, code.co_firstlineno)
        return sys.monitoring.DISABLE

    def _global(self, frame: FrameType, event: str, arg: Any) -> Any:
        code = frame.f_code
        try:
            return self.local[code]
        except KeyError:
            pass
        rel = self._path(code.co_filename)
        tracer = None if rel is None else self._tracer_for(rel)
        self.local[code] = tracer
        return tracer

    def _tracer_for(self, rel: str) -> Any:
        def local(frame: FrameType, event: str, arg: Any) -> Any:
            if event == "line":
                lines = self.current.get(rel)
                if lines is None:
                    lines = self.current[rel] = set()
                lines.add(frame.f_lineno)
            return local

        return local

    def _switch(self, lines: dict[str, set[int]]) -> None:
        self.current = lines
        if self.tool is not None:
            sys.monitoring.restart_events()
        elif sys.gettrace() != self._global:
            self.lost = True

    def stop(self) -> None:
        if self.tool is not None:
            sys.monitoring.set_events(self.tool, 0)
            sys.monitoring.free_tool_id(self.tool)
            self.tool = None
        else:
            sys.settrace(None)
            threading.settrace(None)  # type: ignore[arg-type,unused-ignore]  # stubs vary

    # ── contexts ──

    def begin_test(self) -> None:
        self.spawned = False
        self.stack = []
        self._switch({})

    def end_test(self) -> tuple[dict[str, set[int]], bool]:
        lines = self.current if not self.stack else self.stack[0]
        self.stack = []
        self._switch(self.shared)
        return lines, self.spawned

    def enter_shared(self) -> None:
        self.stack.append(self.current)
        self._switch(self.shared)

    def leave_shared(self) -> None:
        if self.stack:
            self._switch(self.stack.pop())

    def audit(self, event: str, args: Any) -> None:
        if event in _SPAWN:
            if self.current is self.shared:
                self.spawned_outside = True
            else:
                self.spawned = True


def _sorted(lines: dict[str, set[int]]) -> dict[str, list[int]]:
    return {path: sorted(lines[path]) for path in sorted(lines)}


class _Plugin:
    def __init__(self, out: str | None, root: str | None, select: str | None) -> None:
        self.out = out
        self.selected: int | None = None
        self.wanted: set[str] | None = None
        if select:
            with open(select, encoding="utf-8") as fh:
                self.wanted = set(json.load(fh))
        self.outcomes: dict[str, str] = {}
        self.recorder: _Recorder | None = None
        if root:
            force = os.environ.get("FORGE_COVMAP_TRACER") == "settrace"
            self.recorder = _Recorder(root, force)
            sys.addaudithook(self._audit)

    def _audit(self, event: str, args: Any) -> None:
        if self.recorder is not None:
            self.recorder.audit(event, args)

    def _write(self, record: dict[str, Any]) -> None:
        if not self.out:
            return
        with open(self.out, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
            fh.flush()

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(
        self, session: pytest.Session, config: pytest.Config, items: list[pytest.Item]
    ) -> None:
        if self.wanted is None:
            return
        keep = [item for item in items if item.nodeid in self.wanted]
        dropped = [item for item in items if item.nodeid not in self.wanted]
        if dropped:
            config.hook.pytest_deselected(items=dropped)
        items[:] = keep
        self.selected = len(keep)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_protocol(self, item: pytest.Item, nextitem: Any) -> Iterator[None]:
        if self.recorder is not None:
            self.recorder.begin_test()
        yield
        if self.recorder is None:
            return
        lines, spawned = self.recorder.end_test()
        outcome = self.outcomes.pop(item.nodeid, "passed")
        self._write({"test": item.nodeid, "outcome": outcome, "spawned": spawned,
                     "lines": _sorted(lines)})  # fmt: skip

    @pytest.hookimpl(hookwrapper=True)
    def pytest_fixture_setup(self, fixturedef: Any, request: Any) -> Iterator[None]:
        recorder = self.recorder
        if recorder is None or getattr(fixturedef, "scope", "function") == "function":
            yield
            return
        # A wide fixture's teardown runs inside whichever test happens to be last to use
        # it. Finalizers run last-added first, so one added before the fixture's own
        # (a generator's code after ``yield``, ``request.addfinalizer``) runs after it,
        # and one added after runs before it: together they send the teardown's lines
        # to the session record too.
        fixturedef.addfinalizer(recorder.leave_shared)
        recorder.enter_shared()
        try:
            yield
        finally:
            recorder.leave_shared()
            fixturedef.addfinalizer(recorder.enter_shared)

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        outcome = "failed" if report.failed else "skipped" if report.skipped else "passed"
        before = self.outcomes.get(report.nodeid, "passed")
        if _RANK[outcome] > _RANK[before]:
            self.outcomes[report.nodeid] = outcome
        else:
            self.outcomes.setdefault(report.nodeid, before)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: Any) -> Iterator[None]:
        yield
        python = f"{sys.version_info[0]}.{sys.version_info[1]}"
        record: dict[str, Any] = {"session": True, "selected": self.selected, "python": python}
        if self.recorder is not None:
            self.recorder.stop()
            record.update(tracer=self.recorder.tracer, lines=_sorted(self.recorder.shared),
                          spawned=self.recorder.spawned_outside,
                          lost=self.recorder.lost)  # fmt: skip
        self._write(record)


def _from_env() -> _Plugin | None:
    out = os.environ.get("FORGE_COVMAP_OUT")
    select = os.environ.get("FORGE_COVMAP_SELECT")
    if not (out or select):
        return None
    return _Plugin(out, os.environ.get("FORGE_COVMAP_ROOT"), select)


# Tracing starts when pytest imports this module, before any conftest.py is loaded, so
# code that conftest files import or run is recorded too.
_PLUGIN = _from_env()


def pytest_configure(config: pytest.Config) -> None:
    if _PLUGIN is not None and not config.pluginmanager.is_registered(_PLUGIN):
        config.pluginmanager.register(_PLUGIN, "forge-covmap")
