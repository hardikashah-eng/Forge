"""A failed GitHub call in ``forge post``/``forge approve`` is one line and exit 2 (the gate
step still fails), never a traceback and never a pass."""

import argparse
import io
import json
import re
import urllib.error
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from forge import cli, commands, github, github_errors

SHA = "c" * 40
FP = "fedcba9876543210" * 4
TOKEN = "fake" + "-gh-" + "value"  # built from pieces so no scanner mistakes it for a secret


def _http_error(url: str, code: int, reason: str, headers: dict[str, str] | None = None) -> Any:
    msg = Message()
    for key, value in (headers or {}).items():
        msg[key] = value
    return urllib.error.HTTPError(url, code, reason, msg, io.BytesIO(b""))


def _github(monkeypatch: pytest.MonkeyPatch, failing: str, error: Exception) -> list[str]:
    """Fake the GitHub API: the call (``METHOD url``) that ``failing`` matches raises."""
    calls: list[str] = []
    gate_status = {"context": github.STATUS_CONTEXT, "creator": {"login": "github-actions[bot]"},
                   "description": github.review_description(FP, "needs 1 more", False)}  # fmt: skip

    def fake(token: str, method: str, url: str, body: dict[str, Any] | None = None) -> Any:
        call = f"{method} {url}"
        calls.append(call)
        if re.search(failing, call):
            raise error
        if "/statuses?" in url:
            return [gate_status] if "page=1" in url else []
        if r"/reviews\?" in url or "/comments?" in url or "/files?" in url:
            return []
        if url.endswith("/pulls/7"):
            return {"user": {"login": "dev"}}
        return {"html_url": "https://example.invalid/c/1"}

    monkeypatch.setattr(github, "_request", fake)
    monkeypatch.setenv("FORGE_GITHUB_TOKEN", TOKEN)
    return calls


def _post(tmp_path: Path, gate: str) -> int:
    card = tmp_path / "scorecard.json"
    card.write_text(json.dumps({"gate": gate, "fingerprint": FP, "dimensions": []}))
    return cli.main(["post", "--repository", "o/r", "--pr", "7", "--sha", SHA,
                     "--scorecard", str(card)])  # fmt: skip


def _one_line(err: str) -> str:
    lines = [line for line in err.splitlines() if line.strip()]
    assert "Traceback" not in err
    assert TOKEN not in err
    assert len(lines) == 1, err
    return lines[0]


def test_post_names_a_failed_status_write_and_exits_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    refused = _http_error("https://api.github.com/x", 401, "Unauthorized")
    _github(monkeypatch, r"^POST .*/statuses/", refused)
    assert _post(tmp_path, "pass") == 2  # never 0: a status GitHub refused is not a pass
    line = _one_line(capsys.readouterr().err)
    assert line.startswith("forge: post: GitHub call set_status failed: HTTP 401 Unauthorized")


def test_post_names_a_failed_review_read_before_any_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = _github(monkeypatch, r"/reviews\?",
                    _http_error("https://api.github.com/x", 404, "Not Found"))  # fmt: skip
    assert _post(tmp_path, "review") == 2
    assert not any("/statuses/" in c and c.startswith("POST") for c in calls)
    line = _one_line(capsys.readouterr().err)
    assert "GitHub call reviews failed: HTTP 404 Not Found" in line


def test_approve_reports_a_rate_limit_on_the_status_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    limited = _http_error("https://api.github.com/x", 403, "rate limit exceeded",
                          {"X-RateLimit-Remaining": "0"})  # fmt: skip
    _github(monkeypatch, r"/statuses\?", limited)
    assert cli.main(["approve", "--repository", "o/r", "--pr", "7", "--sha", SHA]) == 2
    line = _one_line(capsys.readouterr().err)
    assert line == ("forge: approve: GitHub call statuses failed: HTTP 403 rate limit exceeded "
                    "(rate limited); status not changed")  # fmt: skip


def test_approve_names_a_failed_author_lookup(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _github(monkeypatch, r"^GET .*/pulls/7$",
            _http_error("https://api.github.com/x", 422, "Unprocessable Entity"))  # fmt: skip
    assert cli.main(["approve", "--repository", "o/r", "--pr", "7", "--sha", SHA]) == 2
    line = _one_line(capsys.readouterr().err)
    assert "GitHub call pr_author failed: HTTP 422 Unprocessable Entity" in line


def test_a_network_error_is_one_line_with_the_token_blanked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _github(monkeypatch, "/statuses/", urllib.error.URLError(f"proxy refused Bearer {TOKEN}"))
    assert _post(tmp_path, "block") == 2
    line = _one_line(capsys.readouterr().err)
    assert "GitHub call set_status failed: proxy refused Bearer ***" in line


def test_an_error_from_outside_github_still_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _github(monkeypatch, "nothing fails", OSError("unused"))

    def broken(*_: Any) -> str:
        raise OSError("disk full")

    monkeypatch.setattr(commands, "post_note", broken)
    with pytest.raises(OSError, match="disk full"):
        _post(tmp_path, "pass")


def test_describe_and_failed_call() -> None:
    too_many = _http_error("https://api.github.com/x", 429, "Too Many Requests")
    assert github_errors.describe(too_many) == "HTTP 429 Too Many Requests (rate limited)"
    assert github_errors.describe(OSError("a  b\nc"), ("b",)) == "a *** c"
    assert github_errors.failed_call(ValueError("not from github")) is None


def test_guard_github_calls_keeps_the_name_and_passes_results_through(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _github(monkeypatch, r"/pulls/9$", _http_error("https://api.github.com/x", 502, "Bad Gateway"))

    def lookup(args: Any) -> int:
        """Look up an author."""
        return len(github.pr_author("t", "o/r", args.pr))

    guarded = github_errors.guard_github_calls(lookup)
    assert (guarded.__name__, guarded.__doc__) == ("lookup", "Look up an author.")
    assert guarded(argparse.Namespace(command="demo", pr=7)) == 3  # "dev"
    assert guarded(argparse.Namespace(command="demo", pr=9)) == 2
    line = _one_line(capsys.readouterr().err)
    assert line.startswith("forge: demo: GitHub call pr_author failed: HTTP 502 Bad Gateway")
