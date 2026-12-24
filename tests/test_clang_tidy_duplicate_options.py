"""clang-tidy CheckOptions that name a key twice are read, not a crash.

``.clang-tidy``'s list form can repeat a key, and YAML types the values (``25`` is an int,
``'30'`` a string, an empty ``value:`` is None). Ordering the options compared the values
whenever two keys tied, so such a file raised TypeError out of ``forge propose-standards``
and the MCP tool instead of being read.
"""

import subprocess
from pathlib import Path

import pytest

from forge import adopt, cli, lintconfig

THRESHOLD = "readability-function-cognitive-complexity.Threshold"


def _options(*entries: str) -> str:
    return "Checks: -*,bugprone-*\nCheckOptions:\n" + "".join(entries)


def _entry(key: str, value: str | None) -> str:
    text = f"  - key: {key}\n"
    return text + ("    value:\n" if value is None else f"    value: {value}\n")


def _options_read(text: str) -> list[tuple[str, object, str]]:
    configs = lintconfig.parse({".clang-tidy": text})
    assert [(f.path, f.status) for f in configs.files] == [(".clang-tidy", "read")]
    return [(s.key, s.value, s.kind) for s in configs.settings if s.key != "Checks"]


def test_a_key_repeated_with_a_number_and_a_string_is_read() -> None:
    got = _options_read(_options(_entry(THRESHOLD, "25"), _entry(THRESHOLD, "'30'")))
    key = f"CheckOptions.{THRESHOLD}"
    assert got == [(key, 25, "complexity"), (key, "30", "complexity")]


def test_a_key_repeated_with_an_empty_value_is_read() -> None:
    key = "readability-identifier-naming.ClassCase"
    got = _options_read(_options(_entry(key, "CamelCase"), _entry(key, None)))
    assert got == [
        (f"CheckOptions.{key}", "CamelCase", "naming"),
        (f"CheckOptions.{key}", None, "naming"),
    ]


def test_a_key_repeated_with_mapping_values_is_read() -> None:
    key = "modernize-loop-convert.MinConfidence"
    got = _options_read(_options(_entry(key, "{a: 1}"), _entry(key, "{b: 2}")))
    assert got == [
        (f"CheckOptions.{key}", {"a": 1}, "native"),
        (f"CheckOptions.{key}", {"b": 2}, "native"),
    ]


def test_options_stay_in_key_order() -> None:
    text = _options(_entry("z-check.Option", "1"), _entry("a-check.Option", "'x'"))
    assert [key for key, _, _ in _options_read(text)] == [
        "CheckOptions.a-check.Option",
        "CheckOptions.z-check.Option",
    ]


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for var in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{var}_NAME", "t")
        monkeypatch.setenv(f"GIT_{var}_EMAIL", "t@e.com")
    path = tmp_path / "repo"
    path.mkdir()
    (path / ".clang-tidy").write_text(
        _options(_entry(THRESHOLD, "25"), _entry(THRESHOLD, "'30'")), encoding="utf-8"
    )
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "init"]):
        subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)
    return path


def test_propose_standards_lists_both_values(repo: Path) -> None:
    proposal = adopt.propose(repo)
    entries = [
        (e.value, e.status)
        for e in proposal.languages["cpp"].entries
        if e.setting == f"CheckOptions.{THRESHOLD}"
    ]
    assert entries == [(25, "native"), ("30", "native")]


def test_the_cli_writes_the_cpp_proposal(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["propose-standards", "--repo", str(repo), "--out-dir", "-"]) == 0
    out = capsys.readouterr().out
    assert out.count(f"setting: CheckOptions.{THRESHOLD}\n") == 2
