"""A policy or standards file that can't be read is an input error (exit 2), said plainly.

Before: pydantic or PyYAML tracebacks that exited 1, the same code as a blocked gate.
"""

from pathlib import Path

import pytest

from forge import cli
from forge.configerror import ConfigError
from forge.context import open_context
from tests.test_compliance import _commit, _repo


def _change(tmp_path: Path, config: dict[str, str]) -> tuple[Path, str, str]:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", **config}, "base")
    head = _commit(repo, {"src/pkg/mod.py": "VALUE: int = 1\n"}, "head")
    return repo, base, head


def _run(command: str, repo: Path, base: str, head: str, *extra: str) -> int:
    return cli.main([command, "--repo", str(repo), "--base", base, "--head", head, *extra])


def test_unknown_policy_key_exits_2_and_names_the_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    policy = "dimensions:\n  risk:\n    informatonal: true\n"
    repo, base, head = _change(tmp_path, {".forge/policy.yaml": policy})

    status = _run("score", repo, base, head, "--fail-on", "never")

    out = capsys.readouterr()
    assert status == 2
    assert out.out == ""
    assert ".forge/policy.yaml" in out.err
    assert "dimensions.risk.informatonal: unknown key" in out.err
    assert "Traceback" not in out.err


def test_policy_that_is_not_yaml_exits_2_from_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base, head = _change(tmp_path, {".forge/policy.yaml": "gate: [review_below\n"})

    status = _run("check", repo, base, head)

    err = capsys.readouterr().err
    assert status == 2
    assert "not valid YAML at line 2" in err


def test_wrong_type_in_policy_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    policy = "dimensions:\n  risk:\n    enabled: sometimes\n"
    repo, base, head = _change(tmp_path, {".forge/policy.yaml": policy})

    status = _run("score", repo, base, head)

    err = capsys.readouterr().err
    assert status == 2
    assert "dimensions.risk.enabled:" in err
    assert "'sometimes'" in err


def test_unquoted_toolchain_pin_says_to_quote_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    override = "language: python\ntoolchain:\n  python: 3.10\n"
    repo, base, head = _change(tmp_path, {".forge/standards/python.yaml": override})

    status = _run("check", repo, base, head)

    err = capsys.readouterr().err
    assert status == 2
    assert ".forge/standards/python.yaml" in err
    assert "toolchain.python: 3.1 is a number" in err
    assert "quote it" in err


def test_the_error_names_the_policy_revision_not_the_pr(tmp_path: Path) -> None:
    # The PR fixes the file, but the trusted copy is the base's: still refused, and the
    # message says which revision it read.
    repo = _repo(tmp_path)
    bad = "dimensions:\n  risk:\n    bogus: 1\n"
    base = _commit(repo, {"src/pkg/__init__.py": "", ".forge/policy.yaml": bad}, "base")
    head = _commit(repo, {".forge/policy.yaml": "dimensions: {}\n"}, "head")

    with pytest.raises(ConfigError, match=f".forge/policy.yaml at {base[:12]}"):
        with open_context(repo, base, head):
            pass


def test_config_error_is_still_a_value_error(tmp_path: Path) -> None:
    # Callers that already catch ValueError (pydantic's ValidationError is one) keep working.
    repo, base, head = _change(tmp_path, {".forge/policy.yaml": "gate: 7\n"})

    with pytest.raises(ValueError, match="gate"):
        with open_context(repo, base, head):
            pass


def test_valid_config_still_scores(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = {
        ".forge/policy.yaml": "dimensions:\n  risk:\n    informational: true\n",
        ".forge/standards/python.yaml": 'language: python\ntoolchain:\n  python: "3.12"\n',
    }
    repo, base, head = _change(tmp_path, config)

    status = _run("score", repo, base, head, "--only", "risk", "--fail-on", "never")

    assert status == 0
    assert "Forge scorecard" in capsys.readouterr().out
