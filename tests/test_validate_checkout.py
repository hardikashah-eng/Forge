"""``forge outcomes`` / ``backtest`` / ``replay`` with a repo argument that isn't there."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from forge import cli
from forge.commands import validate


def _exit_code(argv: list[str]) -> int | str | None:
    with pytest.raises(SystemExit) as info:
        cli.main(argv)
    return info.value.code


def test_outcomes_with_a_mistyped_path_is_a_clean_input_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "no-such-clone"
    assert _exit_code(["outcomes", str(missing)]) == 2
    err = capsys.readouterr().err
    assert f"no such directory: {missing}" in err
    assert "Traceback" not in err


def test_backtest_with_a_mistyped_relative_path_is_a_clean_input_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert _exit_code(["backtest", "./typo-repo", "--count", "1", "--out", "bt"]) == 2
    assert "no such directory: ./typo-repo" in capsys.readouterr().err
    assert not (tmp_path / "bt").exists()


def test_replay_shares_the_clean_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert _exit_code(["replay", "typo-repo", "--out", "rp"]) == 2
    assert "no such directory: typo-repo" in capsys.readouterr().err


def test_a_url_that_does_not_clone_says_why(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    url = (tmp_path / "gone").as_uri()  # file:// URL, so no network
    assert _exit_code(["outcomes", url]) == 2
    err = capsys.readouterr().err
    reason = err.split(f"could not clone {url}: ", 1)[1]
    assert "gone" in reason  # git's own "fatal:" reason, not its trailing advice
    assert "Traceback" not in err and "CalledProcessError" not in err


def test_a_local_clone_is_used_in_place(tmp_path: Path) -> None:
    repo = tmp_path / "clone"
    repo.mkdir()
    assert validate._checkout(str(repo), tmp_path / "work") == repo


def test_a_url_that_clones_is_cloned(tmp_path: Path) -> None:
    src = tmp_path / "src"
    subprocess.run(["git", "init", "-q", str(src)], check=True)
    dest = validate._checkout(src.as_uri(), tmp_path)
    assert dest == tmp_path / "repo" and (dest / ".git").is_dir()


@pytest.mark.parametrize("url", ["git@example.invalid:owner/repo.git", "example.invalid:repo"])
def test_scp_style_urls_are_still_cloned_not_called_missing(
    url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[list[str]] = []

    def fake_run(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert validate._checkout(url, tmp_path) == tmp_path / "repo"
    assert seen == [["git", "clone", "--quiet", url, str(tmp_path / "repo")]]
