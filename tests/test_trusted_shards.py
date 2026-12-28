"""A complete paired runner plan, not a passing subset."""

from pathlib import Path

from forge.testrun import Evidence, Run


def test_missing_or_duplicate_runner_shards_refuse() -> None:
    base = Run(
        language="python",
        tree="base",
        tool="pytest",
        commands=[],
        isolation="user",
        ran=True,
        exit_code=0,
    )
    head = base.model_copy(update={"tree": "head"})
    evidence = Evidence(
        base="b", head="h", policy_revision="p", runs=[base, head], planned_shards=["python"]
    ).seal()
    assert evidence.shard_errors() == []
    assert evidence.model_copy(update={"runs": [head]}).shard_errors() == [
        "missing trusted shard: python/base"
    ]
    assert (
        "duplicate or unexpected trusted shard"
        in evidence.model_copy(update={"runs": [base, head, head]}).shard_errors()
    )
    timed_out = head.model_copy(update={"ran": False, "exit_code": 124})
    assert evidence.model_copy(update={"runs": [base, timed_out]}).shard_errors() == [
        "incomplete trusted shard: python/head"
    ]
    assert (
        evidence.model_copy(update={"planned_shards": ["go", "python"]}).seal().fingerprint
        != evidence.fingerprint
    )


def test_compliance_blocks_partial_receipt(tmp_path: Path) -> None:
    from forge import compliance
    from tests.test_compliance import _commit, _repo

    repo = _repo(tmp_path)
    base = _commit(repo, {"example.py": "value = 1\n"}, "base")
    head = _commit(repo, {"example.py": "value = 2\n"}, "head")
    head_run = Run(
        language="python",
        tree="head",
        tool="pytest",
        commands=[],
        isolation="user",
        ran=True,
        exit_code=0,
    )
    receipt = Evidence(
        base=base, head=head, policy_revision=base, runs=[head_run], planned_shards=["python"]
    ).seal()
    verdict = compliance.check(repo, base, head, test_evidence=receipt)
    assert verdict.gate == "block"
    assert any(
        "missing trusted shard: python/base" in message
        for language in verdict.languages
        for message in language.check_errors
    )
