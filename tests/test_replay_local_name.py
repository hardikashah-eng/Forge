"""``forge replay`` without ``--name`` records the clone's own name, even when run as
``forge replay .`` (as docs/review-label.md shows) or pointed at ``<clone>/.git``."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from forge import cli, proof
from forge.commands import replay as replay_cmd

_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}  # fmt: skip


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=_ENV)


def _clone(parent: Path, name: str) -> Path:
    repo = parent / name
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    (repo / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-q", "-m", "init")
    return repo


def _replay(arg: str, out: Path, *extra: str) -> int:
    return cli.main(["replay", arg, "--controls-per-positive", "0", "--runs", "1",
                     "--out", str(out), *extra])  # fmt: skip


def test_dot_names_the_clone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(_clone(tmp_path, "flask"))
    assert replay_cmd.repo_name(".") == "flask"
    assert replay_cmd.repo_name("./") == "flask"


def test_parent_dir_and_git_dir_name_the_clone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _clone(tmp_path, "flask")
    (repo / "docs").mkdir()
    monkeypatch.chdir(repo / "docs")
    assert replay_cmd.repo_name("..") == "flask"
    assert replay_cmd.repo_name("../.git") == "flask"
    assert replay_cmd.repo_name(str(repo / ".git")) == "flask"
    assert replay_cmd.repo_name(str(repo / ".git") + "/") == "flask"


def test_named_paths_and_urls_keep_their_names(tmp_path: Path) -> None:
    repo = _clone(tmp_path, "flask")
    bare = tmp_path / "click.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True, capture_output=True)
    assert replay_cmd.repo_name(str(repo)) == "flask"
    assert replay_cmd.repo_name(str(repo) + "/") == "flask"
    assert replay_cmd.repo_name(str(bare)) == "click"
    assert replay_cmd.repo_name("https://github.com/pallets/flask.git") == "flask"
    assert replay_cmd.repo_name("https://github.com/pallets/flask/") == "flask"


def test_a_symlinked_clone_keeps_the_name_it_was_given(tmp_path: Path) -> None:
    link = tmp_path / "jinja"
    link.symlink_to(_clone(tmp_path / "store", "0f3a9c"))
    assert replay_cmd.repo_name(str(link)) == "jinja"


def test_replay_dot_records_the_clone_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(_clone(tmp_path, "flask"))
    out = tmp_path / "out"
    assert _replay(".", out) == 0
    assert json.loads((out / "plan.json").read_text(encoding="utf-8"))["repo"] == "flask"
    assert (out / "backtest.md").read_text(encoding="utf-8").startswith("# Backtest: flask\n")


def test_name_option_still_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(_clone(tmp_path, "flask"))
    out = tmp_path / "out"
    assert _replay(".", out, "--name", "pallets/flask") == 0
    assert json.loads((out / "plan.json").read_text(encoding="utf-8"))["repo"] == "pallets/flask"


def test_proof_coverage_keeps_clones_replayed_from_dot_apart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("click", "flask"):
        monkeypatch.chdir(_clone(tmp_path / "src", name))
        assert _replay(".", tmp_path / "proof" / name) == 0
    table = proof.coverage(tmp_path / "proof")
    assert "| click | 0 | 0 | yes |" in table
    assert "| flask | 0 | 0 | yes |" in table
    assert "| . |" not in table
