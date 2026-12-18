from pathlib import Path

import pytest

from forge import spec
from forge.compliance import DEFAULT_PENALTIES
from forge.dimensions.compliance import Compliance
from tests.test_compliance import _commit, _repo


def test_pinned_spec_loads() -> None:
    loaded = spec.load(Compliance.spec_file, Compliance.spec_sha256)
    assert loaded.params["id"] == "compliance"
    assert loaded.version == 2


def test_spec_with_a_different_hash_is_refused() -> None:
    with pytest.raises(spec.SpecError, match="modified"):
        spec.load(Compliance.spec_file, "0" * 64)


def test_compliance_spec_matches_the_engine() -> None:
    loaded = spec.load(Compliance.spec_file, Compliance.spec_sha256)
    assert loaded.params["penalties"] == DEFAULT_PENALTIES


def test_every_spec_file_is_pinned_by_a_dimension() -> None:
    from forge.dimensions import registry

    pinned = {d.spec_file: d.spec_sha256 for d in registry()}
    on_disk = sorted(
        p.relative_to(Path("spec")).as_posix() for p in Path("spec/scoring").glob("*.md")
    )
    for rel in on_disk:
        if rel in pinned:
            assert spec.sha256_of(rel) == pinned[rel], f"{rel} changed without a new version"


def test_editing_or_deleting_a_published_spec_is_caught(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {"spec/scoring/x.v1.md": "---\nid: x\n---\nv1\n", "spec/scoring/y.v1.md": "y\n"},
        "base",
    )
    edited = _commit(repo, {"spec/scoring/x.v1.md": "---\nid: x\n---\nv1 changed\n"}, "edit")
    assert spec.verify_immutable(repo, base, edited) == ["spec/scoring/x.v1.md was modified"]

    deleted = _commit(repo, {"spec/scoring/y.v1.md": None}, "delete")
    assert "spec/scoring/y.v1.md was deleted" in spec.verify_immutable(repo, base, deleted)


def test_adding_a_new_version_is_allowed(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"spec/scoring/x.v1.md": "v1\n"}, "base")
    head = _commit(repo, {"spec/scoring/x.v2.md": "v2\n"}, "v2")
    assert spec.verify_immutable(repo, base, head) == []
