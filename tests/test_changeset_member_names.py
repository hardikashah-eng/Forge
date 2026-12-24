"""Change-set members are keyed by name, so a manifest can't name two members the same."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from forge import changeset


def _member(name: str, repo: str) -> dict[str, str]:
    return {"name": name, "repo": repo, "base": "main"}


def test_a_repeated_member_name_is_refused() -> None:
    members = [_member("svc", "/r/a"), _member("svc", "/r/b"), _member("web", "/r/c")]
    with pytest.raises(ValidationError, match="member names must be unique; repeated: svc"):
        changeset.Manifest.model_validate({"link": "J-1", "members": members})


def test_every_repeated_name_is_listed() -> None:
    members = [_member(n, f"/r/{i}") for i, n in enumerate(["web", "api", "web", "api"])]
    with pytest.raises(ValidationError, match="repeated: api, web"):
        changeset.Manifest.model_validate({"link": "J-1", "members": members})


def test_a_manifest_file_with_a_repeated_name_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "changeset.yaml"
    path.write_text(
        "link: J-1\nmembers:\n"
        "  - {name: svc, repo: a, base: main}\n"
        "  - {name: svc, repo: b, base: main}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError, match="repeated: svc"):
        changeset.load_manifest(path)


def test_distinct_names_still_load(tmp_path: Path) -> None:
    path = tmp_path / "changeset.yaml"
    path.write_text(
        "link: J-1\nmembers:\n"
        "  - {name: api, repo: a, base: main}\n"
        "  - {name: web, repo: b, base: main}\n",
        encoding="utf-8",
    )
    manifest = changeset.load_manifest(path)
    assert [m.name for m in manifest.members] == ["api", "web"]
    assert manifest.members[0].repo == (tmp_path / "a").resolve()
