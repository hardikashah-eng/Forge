from pathlib import Path

from forge import changeset, spec
from tests.test_compliance import BASE_MOD, HEAD_MOD, _commit, _repo


def _member(tmp_path: Path, name: str, head_text: str) -> changeset.Member:
    (tmp_path / name).mkdir()
    repo = _repo(tmp_path / name)
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/mod.py": BASE_MOD}, "base")
    head = _commit(repo, {"src/pkg/mod.py": head_text}, "head")
    return changeset.Member(name=name, repo=repo, base=base, head=head)


def test_change_set_takes_the_worst_member_and_gates_together(tmp_path: Path) -> None:
    clean = _member(tmp_path, "api", BASE_MOD + "\n\nVALUE: int = 1\n")
    broken = _member(
        tmp_path, "web", BASE_MOD + "\n\ndef calc(expr: str) -> object:\n    return eval(expr)\n"
    )

    cs = changeset.score_changeset(changeset.Manifest(link="JIRA-1", members=[clean, broken]))

    compliance = next(d for d in cs.dimensions if d.id == "compliance")
    assert compliance.method == "min"
    assert compliance.member_scores["api"] == 100
    assert compliance.score == compliance.member_scores["web"]
    assert cs.gate == "block"  # web breaks a blocking rule, so neither merges
    text = changeset.markdown(cs)
    assert "JIRA-1" in text and "together" in text


def test_change_set_is_reproducible(tmp_path: Path) -> None:
    a = _member(tmp_path, "a", HEAD_MOD)
    b = _member(tmp_path, "b", BASE_MOD + "\n\nX: int = 1\n")
    manifest = changeset.Manifest(link="S-9", members=[a, b])

    runs = [changeset.score_changeset(manifest) for _ in range(2)]

    assert runs[0].fingerprint == runs[1].fingerprint


def test_aggregation_methods() -> None:
    def result(name: str, lines: int) -> changeset.MemberResult:
        return changeset.MemberResult.model_construct(
            member=changeset.Member(name=name, repo=Path("."), base="x"),
            changed_lines=lines,
        )

    a, b, c = result("a", 10), result("b", 30), result("c", 60)
    params = spec.load(changeset.SPEC_FILE, changeset.SPEC_SHA256).params
    scored = [(a, 20), (b, 60), (c, 40)]
    assert changeset._aggregate("min", scored, {}, params) == 20
    assert changeset._aggregate("max", scored, {}, params) == 60
    assert changeset._aggregate("sum", scored, {}, params) == 100
    assert changeset._aggregate("weighted_mean", scored, {}, params) == 44  # (200+1800+2400)/100
    critical = {"a": 0.9, "b": 0.5, "c": 1.0}
    assert changeset._aggregate("max_plus_critical", scored, critical, params) == 70
