"""Policy numbers that would quietly loosen the gate are refused when the policy loads.

A negative cap or repeat cost hands points back (a Compliance score above 100, or real
defects erased by a negative integrity cap), and a NaN ``max_criticality`` makes every path
pass auto-approval's criticality check, because nothing compares greater than NaN.
"""

import subprocess
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from forge import compliance, policy
from forge.configerror import ConfigError
from forge.policy import Policy

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load(data: dict[str, Any]) -> Policy:
    return Policy.model_validate(data)


@pytest.mark.parametrize(
    "data",
    [
        {"caps": {"cosmetic": -5}},
        {"caps": {"hygiene": -1}},
        {"caps": {"integrity": -40}},
        {"repeats": {"then": -3}},
        {"repeats": {"full": -1}},
        {"auto_approve": {"max_criticality": float("nan")}},
        {"auto_approve": {"max_criticality": "nan"}},
    ],
)
def test_loosening_numbers_are_refused(data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _load(data)


def test_nan_criticality_in_the_policy_file_is_refused(tmp_path: Path) -> None:
    (tmp_path / ".forge").mkdir()
    (tmp_path / ".forge" / "policy.yaml").write_text(
        "auto_approve:\n  mode: approve\n  max_criticality: .nan\n", encoding="utf-8"
    )
    with pytest.raises(ValidationError, match="max_criticality must be a number, not NaN"):
        policy.load(tmp_path)


@pytest.mark.parametrize(
    ("data", "field", "expected"),
    [
        ({"caps": {"cosmetic": 0, "hygiene": 0, "integrity": 0}}, "caps", (0, 0, 0)),
        ({"repeats": {"full": 0, "then": 0}}, "repeats", (0, 0)),
        ({"auto_approve": {"max_criticality": float("inf")}}, "auto_approve", float("inf")),
        ({"auto_approve": {"max_criticality": 0}}, "auto_approve", 0.0),
    ],
)
def test_edge_values_that_act_as_written_still_load(
    data: dict[str, Any], field: str, expected: Any
) -> None:
    loaded = _load(data)
    if field == "caps":
        assert (loaded.caps.cosmetic, loaded.caps.hygiene, loaded.caps.integrity) == expected
    elif field == "repeats":
        assert (loaded.repeats.full, loaded.repeats.then) == expected
    else:
        assert loaded.auto_approve.max_criticality == expected


def test_forges_own_policy_still_loads() -> None:
    loaded = policy.load(REPO_ROOT)
    assert loaded.source is not None
    assert loaded.policy.caps.integrity >= 0


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


def test_negative_caps_stop_scoring_instead_of_lifting_the_score(tmp_path: Path) -> None:
    # On main this scored 160: an unformatted file's point plus the two negative caps.
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "test")
    (repo / "src" / "pkg").mkdir(parents=True)
    (repo / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / ".forge").mkdir()
    (repo / ".forge" / "policy.yaml").write_text(
        "caps:\n  cosmetic: -30\n  hygiene: -30\n", encoding="utf-8"
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "src" / "pkg" / "fmt.py").write_text("VALUE = {'a':1}\n\n\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "head")

    with pytest.raises(ConfigError, match="greater than or equal to 0"):
        compliance.check(repo, base, "HEAD")
