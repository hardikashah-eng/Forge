"""Append-only files may only gain whole lines, and unusual file names are read as-is."""

import subprocess
from pathlib import Path

import pytest

from forge import immutable, suite

TRACK = "track/a.jsonl"


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True)
    return done.stdout.decode().strip()


def _commit(repo: Path, files: dict[str, bytes]) -> str:
    for name, data in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "change")
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "tester@example.com")
    _git(tmp_path, "config", "user.name", "tester")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    return tmp_path


def _check(repo: Path, base: str, head: str) -> list[str]:
    return immutable.changed_locked_files(
        repo, base, head, ["track"], may_append=lambda p: p.startswith("track/")
    )


def test_extending_the_last_line_without_a_newline_is_an_edit(repo: Path) -> None:
    base = _commit(repo, {TRACK: b'{"pr": 1, "score": 10}'})
    head = _commit(repo, {TRACK: b'{"pr": 1, "score": 10}5\n'})  # score 10 becomes 105
    assert _check(repo, base, head) == [f"{TRACK} changed lines that were already recorded"]


def test_an_append_after_a_missing_newline_starts_a_new_line(repo: Path) -> None:
    base = _commit(repo, {TRACK: b'{"pr": 1}'})
    head = _commit(repo, {TRACK: b'{"pr": 1}\n{"pr": 2}\n'})
    assert _check(repo, base, head) == []
    assert _check(repo, base, _commit(repo, {TRACK: b'{"pr": 1}\r\n{"pr": 2}\r\n'})) == []


def test_ordinary_appends_still_pass(repo: Path) -> None:
    base = _commit(repo, {TRACK: b'{"pr": 1}\n'})
    assert _check(repo, base, _commit(repo, {TRACK: b'{"pr": 1}\n{"pr": 2}\n'})) == []
    empty = _commit(repo, {"track/b.jsonl": b""})
    assert _check(repo, empty, _commit(repo, {"track/b.jsonl": b'{"pr": 3}'})) == []


def test_recorded_line_endings_are_compared_byte_for_byte(repo: Path) -> None:
    base = _commit(repo, {TRACK: b'{"pr": 1}\r\n'})
    head = _commit(repo, {TRACK: b'{"pr": 1}\n{"pr": 2}\n'})
    assert _check(repo, base, head) == [f"{TRACK} changed lines that were already recorded"]


def test_non_ascii_names_are_not_reported_deleted(repo: Path) -> None:
    name = "track/caf\u00e9.jsonl"
    base = _commit(repo, {name: b'{"pr": 1}\n'})
    assert _check(repo, base, _commit(repo, {name: b'{"pr": 1}\n{"pr": 2}\n'})) == []
    head = _commit(repo, {name: b'{"pr": 9}\n'})
    assert _check(repo, base, head) == [f"{name} changed lines that were already recorded"]


def test_locked_suite_with_a_non_ascii_file_name(repo: Path) -> None:
    name = "suites/demo.v1/donn\u00e9es.txt"
    base = _commit(repo, {name: b"one\n"})
    head = _commit(repo, {"suites/demo.v2/README.md": b"next\n"})
    assert suite.verify_locked(repo, base, head) == []
    edited = _commit(repo, {name: b"two\n"})
    assert suite.verify_locked(repo, base, edited) == [f"{name} was modified"]
