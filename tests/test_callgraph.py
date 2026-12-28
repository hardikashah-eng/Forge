"""The resolved Python call graph, its ``call_graph`` collector and the scorecard's
blast-radius section (shown, never scored, never in the fingerprint)."""

from pathlib import Path

import pytest

from forge import callgraph, custom_dimensions, report, scorecard
from tests.test_compliance import _commit, _repo


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path


def _graph(tmp_path: Path, files: dict[str, str]) -> callgraph.Graph:
    return callgraph.build(_tree(tmp_path, files), lambda p: p.startswith("tests/"))


LIB = {
    "src/pkg/__init__.py": "from .core import helper as helper\n",
    "src/pkg/core.py": (
        "LIMIT = 3\n\n"
        "def helper(x):\n    return _inner(x)\n\n"
        "def _inner(x):\n    return x + LIMIT\n\n"
        "class Base:\n    def shared(self):\n        return helper(1)\n\n"
        "class Child(Base):\n"
        "    def go(self):\n        return self.shared()\n"
        "    def rare_method_name(self):\n        return 1\n"
    ),
    "src/pkg/a.py": "import pkg.core as c\n\ndef use_a():\n    return c.helper(2)\n",
    "src/pkg/b.py": "from . import core\n\ndef use_b():\n    return core.Child().go()\n",
    "src/pkg/c.py": "from pkg import helper\n\ndef use_c():\n    return helper(3)\n",
    "src/pkg/d.py": (
        "def use_d(obj, text):\n"
        "    obj.rare_method_name()\n"  # unique in the repo: linked
        "    return text.join([])\n"  # str.join, never a method here
    ),
    "src/pkg/e.py": "from .a import use_a\n\ndef use_e():\n    return use_a()\n",
    "tests/test_pkg.py": "from pkg.e import use_e\n\ndef test_e():\n    assert use_e()\n",
}


def test_names_resolve_through_imports_reexports_and_classes(tmp_path: Path) -> None:
    g = _graph(tmp_path, LIB)
    callers = g.callers_of("pkg.core:helper")
    assert "pkg.a:use_a" in callers  # import pkg.core as c; c.helper()
    assert "pkg.c:use_c" in callers  # re-exported by pkg/__init__.py
    assert "pkg.core:Base.shared" in callers
    assert "pkg.core:Base.shared" in g.edges["pkg.core:Child.go"]  # self. through the base
    assert "pkg.core:Child.go" in g.edges["pkg.b:use_b"]  # core.Child().go() via class
    assert "pkg.core:LIMIT" in g.edges["pkg.core:_inner"]  # a constant is its own unit
    assert "pkg.core:Child.rare_method_name" in g.edges["pkg.d:use_d"]
    # `c` in `c.helper` is one use, of helper, not also of the module
    assert "pkg.core:<module>" not in g.edges["pkg.a:use_a"]


def test_reach_follows_chains_and_counts_files(tmp_path: Path) -> None:
    g = _graph(tmp_path, LIB)
    m = callgraph.metrics(g, "pkg.core:_inner")
    assert m.callers == 0  # only helper, in its own file, calls it
    # a, b (via Child.go -> Base.shared), c, e (via use_a); __init__ only re-exports helper
    assert m.reach == 4
    assert m.tests == 1  # tests/test_pkg.py reaches it through use_e -> use_a
    assert callgraph.metrics(g, "pkg.e:use_e").reach == 0


def test_cycles_terminate(tmp_path: Path) -> None:
    g = _graph(tmp_path, {
        "src/m/x.py": "from m import y\n\ndef f():\n    return y.g()\n",
        "src/m/y.py": "from m import x\n\ndef g():\n    return x.f()\n",
    })  # fmt: skip
    assert callgraph.metrics(g, "m.x:f").reach == 1


def test_common_and_ambiguous_methods_stay_unlinked(tmp_path: Path) -> None:
    g = _graph(tmp_path, {
        "src/q/one.py": "class A:\n    def join(self):\n        pass\n"
                        "    def emit(self):\n        pass\n",
        "src/q/two.py": "class B:\n    def emit(self):\n        pass\n",
        "src/q/use.py": "def f(o):\n    o.join()\n    o.emit()\n",
    })  # fmt: skip
    assert not g.edges.get("q.use:f")
    assert g.ambiguous == 1  # emit: A or B


def test_unit_at_prefers_the_innermost_unit(tmp_path: Path) -> None:
    g = _graph(tmp_path, LIB)
    go = g.unit_at("src/pkg/core.py", 15)
    assert go is not None and go.name == "Child.go"
    limit = g.unit_at("src/pkg/core.py", 1)
    assert limit is not None and limit.name == "LIMIT"
    top = g.unit_at("src/pkg/core.py", 2)  # a blank line between units
    assert top is not None and top.name == "<module>"


def test_a_constant_links_only_what_its_own_value_uses(tmp_path: Path) -> None:
    g = _graph(tmp_path, {
        "src/r/base.py": "def target():\n    return 1\n",
        "src/r/mod.py": "from r import base\n\nTOP = base.target()\nOTHER = 2\n\n"
                        "def uses_other():\n    return OTHER\n",
    })  # fmt: skip
    assert g.edges["r.mod:TOP"] == {"r.base:target"}
    assert callgraph.metrics(g, "r.base:target").reach == 1  # mod, through TOP only
    assert "r.mod:uses_other" not in g.ancestors("r.base:target")


def test_the_same_tree_gives_the_same_graph(tmp_path: Path) -> None:
    a = _graph(tmp_path / "a", LIB)
    b = _graph(tmp_path / "b", LIB)
    assert {k: sorted(v) for k, v in a.edges.items()} == {k: sorted(v) for k, v in b.edges.items()}


def test_too_many_files_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(callgraph, "MAX_FILES", 2)
    with pytest.raises(callgraph.TooLarge):
        _graph(tmp_path, LIB)


# --- through a scoring run --------------------------------------------------------------

REACH = """\
id: blast
title: Blast radius
status: active
direction: lower_is_better
scoring:
  method: weighted
  signals:
    - id: reach
      collector: call_graph
      params: { metric: reach }
      good: 0
      bad: 10
      weight: 1
"""


def _scored(tmp_path: Path, extra: dict[str, str | None] | None = None) -> tuple[Path, str, str]:
    repo = _repo(tmp_path)
    base = _commit(repo, {**LIB, **(extra or {})}, "base")
    head = _commit(repo, {
        "src/pkg/core.py": LIB["src/pkg/core.py"].replace("x + LIMIT", "x + LIMIT + 1"),
        "src/pkg/d.py": LIB["src/pkg/d.py"] + "\nfrom pkg import e\n\ndef more():\n"
                        "    return e.use_e()\n",
    }, "change _inner, and d now uses e")  # fmt: skip
    return repo, base, head


def test_scorecard_shows_blast_radius_outside_the_fingerprint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base, head = _scored(tmp_path)
    card = scorecard.score(repo, base, head)
    b = card.blast_radius
    assert b is not None
    inner = next(u for u in b.units if u.unit == "_inner")
    # a, b, c, e, and now d (more -> use_e -> use_a -> helper)
    assert (inner.lines, inner.callers, inner.reach, inner.tests) == (2, 0, 5, 1)
    assert b.new_edges == ["pkg.d -> pkg.e"]
    md = report.scorecard_markdown(card)
    assert "Blast radius (not scored, not in the fingerprint)" in md
    assert "`src/pkg/core.py` `_inner` | 2 | 0 | 5 |" in md
    # what it measures never moves the fingerprint or the gate
    monkeypatch.setattr(callgraph, "blast_radius",
                        lambda ctx: callgraph.BlastRadius(note="patched"))  # fmt: skip
    other = scorecard.score(repo, base, head)
    assert (other.fingerprint, other.gate) == (card.fingerprint, card.gate)
    assert other.blast_radius is not None and other.blast_radius.note == "patched"


def test_a_tree_it_cant_read_is_a_note_not_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base, head = _scored(tmp_path)

    def broken(ctx: object) -> callgraph.BlastRadius:
        raise RecursionError

    monkeypatch.setattr(callgraph, "blast_radius", broken)
    card = scorecard.score(repo, base, head)
    assert card.blast_radius is not None and "RecursionError" in card.blast_radius.note


def test_removed_functions_are_measured_at_the_base(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    files: dict[str, str | None] = {**LIB}
    base = _commit(repo, files, "base")
    head = _commit(repo, {"src/pkg/a.py": "import pkg.core as c\n",
                          "src/pkg/e.py": "VALUE = 1\n"}, "remove use_a and use_e")  # fmt: skip
    b = scorecard.score(repo, base, head).blast_radius
    assert b is not None
    gone = {u.unit: (u.reach, u.tests) for u in b.units if u.removed}
    assert gone == {"use_a": (1, 1), "use_e": (0, 1)}  # as connected at the base


def test_call_graph_collector_scores_only_where_a_policy_asks(tmp_path: Path) -> None:
    repo, base, head = _scored(tmp_path, {".forge/dimensions/blast.yaml": REACH})
    d = scorecard.score(repo, base, head).dimension("blast")
    assert d is not None
    assert [s.raw for s in d.signals] == [5.0]  # widest reach: _inner
    assert d.score == 50
    # without the reviewed file, no dimension reads the graph
    (tmp_path / "plain").mkdir()
    repo2, base2, head2 = _scored(tmp_path / "plain")
    assert scorecard.score(repo2, base2, head2).dimension("blast") is None


def test_call_graph_new_edges_and_unknown_metrics(tmp_path: Path) -> None:
    edges = REACH.replace("metric: reach", "metric: new_edges").replace("bad: 10", "bad: 1")
    repo, base, head = _scored(tmp_path, {".forge/dimensions/blast.yaml": edges})
    d = scorecard.score(repo, base, head).dimension("blast")
    assert d is not None and [s.raw for s in d.signals] == [1.0]
    spec = custom_dimensions.DimensionFile.model_validate(
        {"id": "x", "title": "x", "scoring": {"signals": [
            {"id": "s", "collector": "call_graph", "params": {"metric": "pagerank"}}]}}
    )  # fmt: skip
    assert custom_dimensions.param_problems(spec) == [
        "signal s: params.metric should be one of callers, reach, calls, new_edges, not 'pagerank'"
    ]


def test_non_python_changes_are_not_measured(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {".forge/dimensions/blast.yaml": REACH, "src/x.go": "package x\n"}, "b")
    head = _commit(repo, {"src/x.go": "package x\n\nfunc F() {}\n"}, "go only")
    card = scorecard.score(repo, base, head)
    d = card.dimension("blast")
    assert d is not None and d.score is None and d.gate == "review"  # never a silent pass
    assert any("not graphed" in i for i in d.incomplete)
    assert card.blast_radius is not None and "not graphed" in card.blast_radius.note
