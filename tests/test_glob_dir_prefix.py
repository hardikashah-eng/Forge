"""Globs written with a leading ``./`` or ``/``, or a trailing ``/``, match what they name.

Before this, ``vendor/`` and ``./src/**`` matched no path at all, so a protected path or a
risk-profile rule written that way silently did nothing.
"""

from typing import Any

import pytest

from forge import globs
from forge.autoapprove import decide
from forge.dimensions.risk import criticality
from forge.policy import AutoApprovePolicy


@pytest.mark.parametrize(
    ("path", "pattern", "expected"),
    [
        ("vendor/lib/a.py", "vendor/", True),
        ("vendor/a.py", "vendor/", True),
        ("src/vendor/a.py", "vendor/", False),  # anchored at the root, like every Forge glob
        ("vendors/a.py", "vendor/", False),
        ("src/pkg/a.py", "./src/**", True),
        ("src/pkg/a.py", "././src/**", True),
        ("src/pkg/a.py", "/src/**", True),
        ("src/pkg/a.py", "./src/", True),
        ("src/pkg/a.py", "src/pkg/", True),
        ("src/pkg/a.py", "src/other/", False),
        ("a/b/migrations/0001.py", "**/migrations/", True),
        ("Dockerfile", "./Dockerfile", True),
        ("x/Dockerfile", "./Dockerfile", False),
        ("src/a.py", "./*.py", False),
        ("a.py", "./*.py", True),
    ],
)
def test_written_forms_match(path: str, pattern: str, expected: bool) -> None:
    assert globs.match(path, pattern) is expected


@pytest.mark.parametrize(
    ("path", "pattern", "expected"),
    [
        ("src/pkg/a.py", "src/**", True),
        ("src/pkg/a.py", "src/*.py", False),
        ("a.py", "**/*.py", True),
        ("CODEOWNERS", "CODEOWNERS", True),
        ("docs/CODEOWNERS", "CODEOWNERS", False),
    ],
)
def test_plain_globs_are_unchanged(path: str, pattern: str, expected: bool) -> None:
    assert globs.match(path, pattern) is expected


def _decide(policy: AutoApprovePolicy, paths: list[str], profile: dict[str, Any]) -> Any:
    return decide(
        policy=policy, gate="pass", paths=paths, lines_changed=10, author="agent",
        agent_allowed=True, profile=profile, codeowned=[],
    )  # fmt: skip


@pytest.mark.parametrize("pattern", ["vendor/", "./vendor/**", "/vendor/**"])
def test_a_protected_directory_holds_auto_approval(pattern: str) -> None:
    policy = AutoApprovePolicy(mode="dry_run", protected_paths=[pattern])
    profile = {"default": 0.1, "rules": []}
    held = _decide(policy, ["vendor/lib/patch.py"], profile)
    assert not held.qualifies
    assert any("protected paths" in r for r in held.reasons), held.reasons
    assert _decide(policy, ["src/ui/button.py"], profile).qualifies


@pytest.mark.parametrize("pattern", ["src/payments/", "./src/payments/**"])
def test_a_critical_directory_rule_scores_its_files(pattern: str) -> None:
    profile = {"default": 0.1, "rules": [{"path": pattern, "score": 0.9}]}
    assert criticality(profile, "src/payments/charge.py", 0.2) == 0.9
    policy = AutoApprovePolicy(mode="dry_run", protected_paths=[])
    held = _decide(policy, ["src/payments/charge.py"], profile)
    assert not held.qualifies
    assert any("criticality 0.9" in r for r in held.reasons), held.reasons
