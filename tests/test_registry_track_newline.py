"""Track records: a new line never joins a last line that lost its newline."""

import json
import subprocess
from pathlib import Path

from forge import cli_agents, registry
from forge.registry import Identity


def _git(repo: Path, *args: str) -> str:
    command = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args]
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout.strip()


def _registry(tmp_path: Path) -> Path:
    root = tmp_path / "registry"
    registry.init(root, "demo")
    identity = Identity(version="1", owner="platform", logins=["bot-agent[bot]"])
    registry.register(root, "bot-agent", identity, by="tester")
    return root


def _strip_final_newline(path: Path) -> None:
    """What an editor or a web edit that drops the last newline leaves behind."""
    path.write_bytes(path.read_bytes().rstrip(b"\n"))


def test_record_ends_a_last_line_that_lost_its_newline(tmp_path: Path) -> None:
    root = _registry(tmp_path)
    path = registry.record(root, "bot-agent", {"repository": "o/r", "pr": 1, "gate": "pass"})
    _strip_final_newline(path)

    registry.record(root, "bot-agent", {"repository": "o/r", "pr": 2, "gate": "block"})

    assert [line["pr"] for line in registry.track(root, "bot-agent")] == [1, 2]
    assert path.read_text(encoding="utf-8").endswith("\n")
    assert len(path.read_text(encoding="utf-8").splitlines()) == 2


def test_record_adds_no_blank_lines(tmp_path: Path) -> None:
    root = _registry(tmp_path)
    for pr in (1, 2, 3):
        path = registry.record(root, "bot-agent", {"repository": "o/r", "pr": pr})
    lines = path.read_text(encoding="utf-8").split("\n")
    assert lines[-1] == ""
    assert all(lines[:-1]) and len(lines) == 4


def test_record_into_an_empty_track_file_starts_on_the_first_line(tmp_path: Path) -> None:
    root = _registry(tmp_path)
    path = root / "track" / "bot-agent.jsonl"
    path.write_bytes(b"")
    registry.record(root, "bot-agent", {"repository": "o/r", "pr": 7})
    assert path.read_text(encoding="utf-8").count("\n") == 1
    assert json.loads(path.read_text(encoding="utf-8"))["pr"] == 7


def test_recorded_lines_stay_whole_and_verify_accepts_the_append(tmp_path: Path) -> None:
    root = _registry(tmp_path)
    path = registry.record(root, "bot-agent", {"repository": "o/r", "pr": 1, "gate": "pass"})
    _strip_final_newline(path)
    _git(tmp_path, "init", "-q", str(root))
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "registry")
    base = _git(root, "rev-parse", "HEAD")
    recorded = path.read_text(encoding="utf-8")

    registry.record(root, "bot-agent", {"repository": "o/r", "pr": 2, "gate": "review"})
    _git(root, "commit", "-qam", "track")

    # The line merged at base is still a whole line of its own, byte for byte.
    assert path.read_text(encoding="utf-8").splitlines()[0] == recorded
    assert registry.verify(root, base) == []


def test_agents_show_and_compare_read_the_track_after_a_lost_newline(tmp_path: Path) -> None:
    root = _registry(tmp_path)
    path = registry.record(root, "bot-agent", {"repository": "o/r", "pr": 1, "gate": "block"})
    _strip_final_newline(path)
    registry.record(root, "bot-agent", {"repository": "o/r", "pr": 2, "gate": "pass"})

    table = cli_agents.compare_markdown(root, ["bot-agent"])
    assert "| Merged PRs | 2 |" in table
    assert "| Blocked at gate | 1 |" in table
