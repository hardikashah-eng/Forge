"""``forge ci-history`` / ``forge review-history``: GitHub errors are one line and exit 2.

The HTTP layer is stubbed at ``urllib.request.urlopen``, so the real request code runs.
"""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from forge import cli

_TOKEN = "t" * 16  # low-entropy stand-in; never a real credential
COMMANDS = ["ci-history", "review-history"]


def _answer(code: int, reason: str, message: str | None = None) -> Any:
    def urlopen(req: urllib.request.Request, timeout: float | None = None) -> Any:
        body = json.dumps({"message": message}).encode() if message is not None else b""
        raise urllib.error.HTTPError(req.full_url, code, reason, {}, io.BytesIO(body))  # type: ignore[arg-type]

    return urlopen


def _run(
    command: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, urlopen: Any
) -> tuple[int, Path]:
    monkeypatch.delenv("FORGE_GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("GITHUB_TOKEN", _TOKEN)
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    out = tmp_path / "history.jsonl"
    return cli.main([command, "acme/widgets", "--out", str(out)]), out


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize(
    ("code", "reason", "message", "shown"),
    [
        (401, "Unauthorized", "Bad credentials", "Unauthorized (Bad credentials)"),
        (404, "Not Found", "Not Found", "Not Found"),
        (403, "Forbidden", "API rate limit exceeded", "Forbidden (API rate limit exceeded)"),
        (429, "Too Many Requests", None, "Too Many Requests"),
    ],
)
def test_http_error_is_one_line_and_exit_2(
    command: str,
    code: int,
    reason: str,
    message: str | None,
    shown: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    status, out = _run(command, tmp_path, monkeypatch, _answer(code, reason, message))
    err = capsys.readouterr().err
    assert status == 2
    assert err == f"forge: GitHub answered HTTP {code} for acme/widgets: {shown}\n"
    assert not out.exists()  # no half-written history


@pytest.mark.parametrize("command", COMMANDS)
def test_token_in_github_answer_is_not_printed(
    command: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    urlopen = _answer(401, "Unauthorized", f"credential {_TOKEN} was refused")
    status, _ = _run(command, tmp_path, monkeypatch, urlopen)
    captured = capsys.readouterr()
    assert status == 2
    assert _TOKEN not in captured.err + captured.out
    assert "***" in captured.err


@pytest.mark.parametrize("command", COMMANDS)
def test_unreachable_github_is_one_line_and_exit_2(
    command: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def urlopen(req: urllib.request.Request, timeout: float | None = None) -> Any:
        raise urllib.error.URLError("Name or service not known")

    status, out = _run(command, tmp_path, monkeypatch, urlopen)
    err = capsys.readouterr().err
    assert status == 2
    assert err == "forge: could not reach GitHub for acme/widgets: Name or service not known\n"
    assert not out.exists()


@pytest.mark.parametrize("command", COMMANDS)
def test_empty_answer_still_writes_the_file(
    command: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Empty(io.BytesIO):
        def __enter__(self) -> _Empty:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

    def urlopen(req: urllib.request.Request, timeout: float | None = None) -> Any:
        return _Empty(b"[]" if "/pulls?" in req.full_url else b"{}")

    status, out = _run(command, tmp_path, monkeypatch, urlopen)
    assert status == 0
    assert out.exists()
