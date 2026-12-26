"""Published evidence must be bound to the selected policy and package version."""

from importlib.metadata import version
from pathlib import Path

from forge import __version__, compliance
from tests.test_compliance import _commit, _repo


def test_installed_cli_package_version_matches_forge() -> None:
    assert version("forge-pr") == __version__


def test_policy_revision_requires_new_verdict(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"calc.py": "def value() -> int:\n    return 1\n"}, "base")
    head = _commit(repo, {"calc.py": "def value() -> int:\n    return 2\n"}, "head")
    prior = compliance.check(repo, base, head)
    receipt = tmp_path / "prior.json"
    receipt.write_text(prior.model_dump_json(), encoding="utf-8")
    before = receipt.read_bytes()
    policy = _commit(
        repo, {".forge/policy.yaml": "version: 1\ngate:\n  review_below: 90\n"}, "policy"
    )
    current = compliance.check(repo, base, head, policy_ref=policy)
    assert current.policy_revision == policy
    assert prior.policy_revision == base
    assert current.fingerprint != prior.fingerprint
    assert receipt.read_bytes() == before
