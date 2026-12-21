"""Secrets in data files: notebooks, env files, fixtures and captures a PR adds them in.

Every token here is built at run time from pieces or a seeded generator, so this file holds
nothing a secret scanner (this repo's gitleaks job, or push protection) would match.
"""

import hashlib
import json
import string
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest

from forge import cli, data_secrets
from forge.mcp_tools import data_secrets as mcp_data_secrets
from tests.test_compliance import _commit, _repo

UPPER_DIGITS = string.ascii_uppercase + string.digits
ALNUM = string.ascii_letters + string.digits


def _tok(n: int, seed: int, alphabet: str = ALNUM) -> str:
    """A deterministic random-looking string with at least one letter and one digit."""
    for attempt in range(1000):
        digest = hashlib.sha512(f"{seed}/{attempt}".encode()).digest()
        value = "".join(alphabet[b % len(alphabet)] for b in digest[:n])
        mixed = any(c.isdigit() for c in value) and any(c.isalpha() for c in value)
        if mixed and not data_secrets.is_placeholder(value):
            return value
    raise AssertionError("no token")


AWS = "AK" + "IA" + _tok(16, 1, UPPER_DIGITS)
GITHUB = "gh" + "p_" + _tok(36, 2)
STRIPE = "sk" + "_live_" + _tok(28, 3)
SLACK = "xo" + "xb-" + "284719305862-9182736450918-" + _tok(24, 4)
GOOGLE = "AI" + "za" + _tok(35, 5)
RANDOM = _tok(24, 6)
URL_PW = _tok(12, 8)
KEY_HEADER = "-----BEGIN " + "RSA PRIVATE KEY-----"
KEY_BODY = _tok(64, 7, string.ascii_letters + string.digits + "+/")
PRIVATE_KEY = f"{KEY_HEADER}\n{KEY_BODY}\n{KEY_BODY}\n-----END RSA PRIVATE KEY-----\n"


def _rules(path: str, text: str) -> list[str]:
    return [h.secret.rule for h in data_secrets.scan(path, text)]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return _repo(tmp_path)


@pytest.mark.parametrize(
    ("path", "kind"),
    [
        (".env", "env"),
        (".env.example", "env"),
        ("deploy/prod.env", "env"),
        ("env.sample", "env"),
        ("notebooks/eda.ipynb", "notebook"),
        ("captures/login.har", "capture"),
        ("tests/fixtures/user.json", "fixture"),
        ("config/settings.example.yaml", "fixture"),
        ("config/app.yaml", "data"),
        ("pyproject.toml", "data"),
        ("package-lock.json", None),
        ("poetry.lock", None),
        ("src/app.py", None),
        ("README.md", None),
    ],
)
def test_file_kind(path: str, kind: str | None) -> None:
    assert data_secrets.file_kind(path) == kind


@pytest.mark.parametrize(
    ("path", "text", "rule"),
    [
        (".env.example", f"AWS_ACCESS_KEY_ID={AWS}\n", "aws-access-key-id"),
        (".env.example", f"GH={GITHUB}\n", "github-token"),
        (".env", f"STRIPE={STRIPE}\n", "stripe-live-key"),
        ("app.yaml", f"slack: {SLACK}\n", "slack-token"),
        ("app.toml", f'key = "{GOOGLE}"\n', "google-api-key"),
        ("app.yaml", f"tls:\n  key: |\n    {KEY_HEADER}\n    {KEY_BODY}\n", "private-key"),
        (".env", f"DB_PASSWORD={RANDOM}\n", "secret-named-value"),
        ("a.yaml", f"auth:\n  apiKey: {RANDOM}\n", "secret-named-value"),
        ("a.json", json.dumps({"clientSecret": RANDOM}), "secret-named-value"),
        ("a.ini", f"[db]\nsecret_key = {RANDOM}\n", "secret-named-value"),
        ("a.yaml", f"url: postgres://app:{URL_PW}@db.prod.acme.io/app\n", "url-password"),
    ],
)
def test_finds(path: str, text: str, rule: str) -> None:
    assert _rules(path, text) == [rule]


@pytest.mark.parametrize(
    ("path", "text"),
    [
        (".env.example", "API_KEY=changeme\nTOKEN=${TOKEN}\nSECRET=<your-secret>\n"),
        (".env.example", "AWS_ACCESS_KEY_ID=AK" + "IAIOSFODNN7EXAMPLE\n"),
        (".env.example", f"GITHUB_TOKEN={'gh' + 'p_' + 'x' * 36}\n"),
        (".env", "PASSWORD=hunter2\nDB_PASSWORD=password123\n"),
        (".env", "SESSION_TOKEN=" + "3f2504e0-4f89-11d3" + "-9a0c-0305e82c3301\n"),
        (".env", f"TOKEN_URL=https://auth.acme.io/{RANDOM}\nAPI_KEY_ID={RANDOM}\n"),
        (".env", f"COMMIT_SHA={RANDOM}\nBUILD={RANDOM}\n"),
        ("a.yaml", "password: ENC[AES256_GCM,data:abc,iv:def,tag:ghi,type:str]\n"),
        ("a.yaml", f"url: postgres://postgres:{URL_PW}@localhost:5432/db\n"),
        ("a.yaml", f"url: postgres://app:{URL_PW}@db:5432/db\n"),
        ("a.yaml", f"url: https://user:{URL_PW}@api.example.com/x\n"),
        ("a.yaml", f"doc: '{KEY_HEADER}...'\n"),
        ("a.json", json.dumps({"password_hash": "$2b$12$" + RANDOM})),
        ("a.json", json.dumps({"description": f"token {RANDOM} in prose"})),
        ("src/app.py", f"API_KEY = '{RANDOM}'\n"),
    ],
)
def test_skips_placeholders_and_non_secrets(path: str, text: str) -> None:
    assert _rules(path, text) == []


def test_helpers() -> None:
    assert data_secrets.entropy("aaaa") == 0 and data_secrets.entropy("ab") == 1
    assert data_secrets.secret_key("clientSecret") and data_secrets.secret_key("X-Api-Key")
    assert not data_secrets.secret_key("secret_name") and not data_secrets.secret_key("tokens")
    assert data_secrets.named_value("Authorization", f"Bearer {RANDOM}") == RANDOM
    assert data_secrets.named_value("description", RANDOM) is None
    header = data_secrets.RULES[0].pattern.search(PRIVATE_KEY)
    assert header and data_secrets.private_key(PRIVATE_KEY, header)
    bare = data_secrets.RULES[0].pattern.search(f"{KEY_HEADER}...")
    assert bare and data_secrets.private_key(f"{KEY_HEADER}...", bare) is None
    assert [r.id for r, _, _ in data_secrets.find_in_text(f"x {AWS} y")] == ["aws-access-key-id"]


def _notebook(outputs: list[dict[str, Any]], source: list[str] | None = None) -> str:
    cell = {"cell_type": "code", "source": source or ["print(1)"], "outputs": outputs}
    return json.dumps({"cells": [{"cell_type": "markdown", "source": "# EDA"}, cell]}, indent=1)


def test_notebook_outputs_are_decoded_and_located() -> None:
    lines = [f"{{'AWS': '{AWS}',\n", f"'GH': '{GITHUB}'}}\n"]
    pem = [line + "\n" for line in PRIVATE_KEY.splitlines()]
    text = _notebook([
        {"output_type": "stream", "name": "stdout", "text": lines},
        {"output_type": "execute_result", "data": {"text/plain": pem, "image/png": AWS}},
    ])  # fmt: skip
    hits = [h.secret for h in data_secrets.scan("eda.ipynb", text)]
    assert [(s.rule, s.where) for s in hits] == [
        ("aws-access-key-id", "cell 2, output 1"),
        ("github-token", "cell 2, output 1"),
        ("private-key", "cell 2, output 2"),
    ]
    assert all(s.line and text.splitlines()[s.line - 1] for s in hits)
    assert hits[2].preview == KEY_HEADER


def test_notebook_source_and_har_headers() -> None:
    nb = _notebook([], source=["import os\n", f"os.environ['OPENAI_API_KEY'] = '{RANDOM}'\n"])
    assert data_secrets.scan("a.ipynb", nb) == []  # source isn't key/value data
    nb = _notebook([], source=[f"token = '{GITHUB}'\n"])
    assert [h.secret.where for h in data_secrets.scan("a.ipynb", nb)] == ["cell 2, source"]
    har = {"log": {"entries": [{"request": {"headers": [
        {"name": "Authorization", "value": f"Bearer {RANDOM}"},
        {"name": "Accept", "value": "application/json"},
    ]}}]}}  # fmt: skip
    [hit] = data_secrets.scan("login.har", json.dumps(har))
    assert (hit.secret.kind, hit.secret.key) == ("capture", "Authorization")


def test_broken_structured_file_falls_back_to_text() -> None:
    assert _rules("a.json", f'{{"token": "{GITHUB}", broken') == ["github-token"]
    assert _rules("a.yaml", f"a: [unclosed\nkey: {AWS}\n") == ["aws-access-key-id"]


def test_previews_never_hold_the_value(repo: Path) -> None:
    base = _commit(repo, {"README.md": "x\n"}, "base")
    env = f"A={AWS}\nB={STRIPE}\nDB_PASSWORD={RANDOM}\nC={SLACK}\nD={GOOGLE}\n"
    head = _commit(repo, {".env.example": env, "k.yaml": f"k: |\n  {KEY_HEADER}\n  {KEY_BODY}\n"},
                   "head")  # fmt: skip
    report = data_secrets.collect(repo, base, head)
    assert len(report.added) == 6
    dumped = report.model_dump_json() + data_secrets.markdown(report)
    for value in (AWS, STRIPE, RANDOM, SLACK, GOOGLE, KEY_BODY[:16]):
        assert value[8:] not in dumped


def test_only_values_the_pr_adds_count(repo: Path) -> None:
    base = _commit(repo, {"tests/fixtures/a.json": json.dumps({"token": GITHUB}),
                          ".env.example": f"OLD={AWS}\n"}, "base")  # fmt: skip
    head = _commit(repo, {"tests/fixtures/a.json": None,
                          "tests/data/a.json": json.dumps({"token": GITHUB}),
                          ".env.example": f"NEW={STRIPE}\n"}, "head")  # fmt: skip
    report = data_secrets.collect(repo, base, head)
    assert [s.rule for s in report.added] == ["stripe-live-key"]
    assert (report.moved, report.removed) == (1, 1)
    assert data_secrets.summary(report) == "1 added (1 stripe-live-key); 1 moved; 1 removed"


def test_large_and_binary_files_are_skipped(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = _commit(repo, {"README.md": "x\n"}, "base")
    head = _commit(repo, {"big.json": json.dumps({"k": GITHUB}) + " " * 200}, "head")
    (repo / "bin.json").write_bytes(b"\0\1" + AWS.encode())
    _commit(repo, {}, "binary")
    monkeypatch.setattr(data_secrets, "MAX_BYTES", 100)
    report = data_secrets.collect(repo, base, head)
    assert report.added == [] and report.skipped and "over 100" in report.skipped[0]
    monkeypatch.undo()
    binary = data_secrets.collect(repo, head, "HEAD")
    assert binary.added == [] and binary.skipped == ["bin.json (binary)"]


def test_markdown_table_and_cap(repo: Path) -> None:
    base = _commit(repo, {"README.md": "x\n"}, "base")
    env = "".join(f"K{i}_TOKEN={_tok(20, 100 + i)}\n" for i in range(30))
    head = _commit(repo, {".env": env}, "head")
    report = data_secrets.collect(repo, base, head)
    text = data_secrets.markdown(report)
    assert text.startswith("\n### Secrets in data files (informational)\n")
    assert "**30**" in text and "…and 5 more" in text
    rows = [line for line in text.splitlines() if line.startswith("| `")]
    assert len(rows) == data_secrets.MAX_ROWS
    assert rows[0].startswith("| `.env:1` (line 1) | env file | Random value under a secret")
    assert data_secrets.markdown(data_secrets.collect(repo, head, head)) == ""


def test_fingerprint_is_stable(repo: Path) -> None:
    base = _commit(repo, {"README.md": "x\n"}, "base")
    head = _commit(repo, {".env": f"A={AWS}\n"}, "head")
    first = data_secrets.collect(repo, base, head)
    assert first.fingerprint == data_secrets.collect(repo, base, head).fingerprint
    assert len(first.fingerprint) == 64


def test_cli_report_and_fail_on(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = _commit(repo, {"README.md": "x\n"}, "base")
    head = _commit(repo, {".env.example": f"A={AWS}\n"}, "head")
    args = ["data-secrets", "--repo", str(repo), "--base", base, "--head", head]
    assert cli.main([*args, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["schema_version"] == data_secrets.SCHEMA
    assert [s["rule"] for s in data["added"]] == ["aws-access-key-id"]
    assert cli.main(args) == 0
    assert "Secrets in data files" in capsys.readouterr().out
    assert cli.main([*args, "--fail-on", "any"]) == 1
    capsys.readouterr()
    clean = ["data-secrets", "--repo", str(repo), "--base", head, "--head", head]
    assert cli.main([*clean, "--fail-on", "any"]) == 0
    assert "none added" in capsys.readouterr().out
    assert cli.main([*args[:-4], "--base", "no-such-ref"]) == 2


def test_scorecard_section_is_never_scored(repo: Path, capsys: pytest.CaptureFixture[str],
                                           tmp_path: Path) -> None:  # fmt: skip
    base = _commit(repo, {"a.py": "x = 1\n"}, "base")
    head = _commit(repo, {"a.py": "x = 2\n", ".env": f"A={AWS}\n"}, "head")
    args = ["score", "--repo", str(repo), "--base", base, "--head", head, "--only", "scope"]
    out = tmp_path / "card.md"
    cli.main([*args, "--json", "--markdown-out", str(out)])
    with_section = json.loads(capsys.readouterr().out)
    assert "Secrets in data files" in out.read_text(encoding="utf-8")
    cli.main([*args, "--json", "--no-data-secrets"])
    assert json.loads(capsys.readouterr().out)["fingerprint"] == with_section["fingerprint"]
    cli.main([*args, "--no-data-secrets"])
    assert "Secrets in data files" not in capsys.readouterr().out


class _Server:
    def __init__(self) -> None:
        self.tools: dict[str, Callable[..., Any]] = {}

    def tool(self) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def add(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.tools[fn.__name__] = fn
            return fn

        return add


def test_mcp_tool(repo: Path) -> None:
    server = _Server()
    mcp_data_secrets.register(cast(Any, server))
    assert set(server.tools) == set(mcp_data_secrets.TOOLS)
    base = _commit(repo, {"README.md": "x\n"}, "base")
    head = _commit(repo, {"eda.ipynb": _notebook([{"output_type": "stream", "text": AWS}])},
                   "head")  # fmt: skip
    result = server.tools["data_secret_report"](str(repo), base, head)
    assert result["by_rule"] == {"aws-access-key-id": 1}
    assert result["added"][0]["where"] == "cell 2, output 1"
    assert result["markdown"].startswith("\n### Secrets in data files")
