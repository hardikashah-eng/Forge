"""Secrets a PR adds in data files: notebook outputs, ``.env`` files and templates, YAML,
JSON and TOML fixtures, HTTP captures (``.har``) and config files.

Secret scanners read these files, but often poorly: repositories commonly exclude
fixtures, examples and notebooks from them, a notebook keeps a cell's output as JSON
strings (a private key there is one escaped line, not the multi-line block a rule
expects), and a ``.env.example`` that someone filled in from their own shell reads as
documentation. This module decodes each file the way its format stores data and looks
for two things:

- **known formats**: tokens whose shape identifies the issuer (AWS key ids, GitHub,
  GitLab, Slack, Stripe live, Google, OpenAI and Anthropic keys, Slack webhooks, private
  key blocks with a body, passwords in URLs to real hosts);
- **secret-named values**: a value under a key named like a secret (``*_TOKEN``,
  ``password``, ``apiKey``, an ``Authorization`` header…) that looks random: 16+
  characters, letters and digits, no spaces, high entropy.

Obvious placeholders (``changeme``, ``${VAR}``, ``<your-key>``, ``xxxx``, AWS's
``EXAMPLE`` keys, encrypted ``ENC[…]`` values, UUIDs, local hosts) are skipped. A secret
counts as *added* only if the PR's files hold more of that exact value after the change
than before, so a moved fixture isn't new. Reads git only and runs nothing from the trees.
Shown on the scorecard; never scored, gated or part of a scorecard's fingerprint. The
value itself is never printed. See docs/data-secrets.md.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
import tomllib
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from forge import gitutil

SCHEMA = "forge.data-secrets/v0"
MAX_BYTES = 5_000_000  # larger files are listed as skipped, not read
MAX_ROWS = 25  # rows in the Markdown table; the JSON has every one

Kind = Literal["notebook", "env", "fixture", "capture", "data"]
KIND_LABEL: dict[str, str] = {
    "notebook": "notebook",
    "env": "env file",
    "fixture": "fixture or example",
    "capture": "HTTP capture",
    "data": "data or config",
}

JSON_EXTS = frozenset({".json", ".ipynb", ".har"})
YAML_EXTS = frozenset({".yaml", ".yml"})
TEXT_EXTS = frozenset({".ini", ".cfg", ".conf", ".properties", ".env", ".tfvars", ".jsonl",
                       ".ndjson"})  # fmt: skip
LOCK_FILES = frozenset({"package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml",
                        "composer.lock", "Pipfile.lock", "flake.lock", "yarn.lock"})  # fmt: skip
FIXTURE_PARTS = frozenset({"test", "tests", "testdata", "test_data", "fixtures", "fixture",
                           "__fixtures__", "examples", "example", "samples", "sample", "mocks",
                           "__mocks__", "spec", "specs", "cassettes"})  # fmt: skip


@dataclass(frozen=True)
class Rule:
    """A token format that identifies its issuer. ``prefix`` characters may be shown."""

    id: str
    label: str
    pattern: re.Pattern[str]
    prefix: int = 4


RULES: tuple[Rule, ...] = (
    Rule("private-key", "Private key",
         re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"), prefix=0),
    Rule("aws-access-key-id", "AWS access key id",
         re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])")),
    Rule("github-token", "GitHub token",
         re.compile(r"(?<![\w])(?:gh[pousr]_[A-Za-z0-9]{36,251}|github_pat_\w{82})(?![\w])")),
    Rule("gitlab-token", "GitLab token",
         re.compile(r"(?<![\w-])glpat-[A-Za-z0-9_\-]{20,}(?![\w-])"), prefix=6),
    Rule("slack-token", "Slack token",
         re.compile(r"(?<![\w-])xox[abposr]-\d{6,}-[0-9A-Za-z\-]{10,}"), prefix=5),
    Rule("slack-webhook", "Slack webhook URL",
         re.compile(r"https://hooks\.slack\.com/services/T[A-Z0-9]{8,}/B[A-Z0-9]{8,}/"
                    r"[A-Za-z0-9]{24}"), prefix=31),
    Rule("stripe-live-key", "Stripe live key",
         re.compile(r"(?<![\w])[rs]k_live_[0-9A-Za-z]{24,}(?![\w])"), prefix=8),
    Rule("google-api-key", "Google API key",
         re.compile(r"(?<![\w-])AIza[0-9A-Za-z_\-]{35}(?![\w-])")),
    Rule("openai-key", "OpenAI API key",
         re.compile(r"(?<![\w-])sk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{20,}T3BlbkFJ"
                    r"[A-Za-z0-9_\-]{20,}"), prefix=3),
    Rule("anthropic-key", "Anthropic API key",
         re.compile(r"(?<![\w-])sk-ant-(?:api|admin)\d{2}-[A-Za-z0-9_\-]{80,}"), prefix=7),
)  # fmt: skip
URL_PASSWORD = Rule("url-password", "Password in a URL",
                    re.compile(r"\b[a-z][a-z0-9+.\-]{1,20}://[^\s:/@\"'<>]{1,64}:"
                               r"(?P<value>[^\s@/\"'<>]{8,128})@(?P<host>[^\s/:\"'<>]+)"),
                    prefix=0)  # fmt: skip
NAMED = Rule("secret-named-value", "Random value under a secret-named key", re.compile("$^"), 0)

_SECRET_KEY = re.compile(
    r"(?:^|_)(?:secret|token|password|passwd|pwd|api_?key|apikey"
    r"|access_?key|private_?key|credentials?|authorization)(?:_|$)"
)
_NOT_SECRET_SUFFIX = frozenset(
    {"url", "uri", "path", "file", "name", "type", "endpoint", "id", "expiry", "expires", "ttl",
     "length", "len", "count", "header", "prefix", "env", "var", "hash", "digest", "sha",
     "checksum", "policy", "format", "field", "label", "in", "at"}
)  # fmt: skip
_PLACEHOLDER_WORDS = re.compile(
    r"example|sample|dummy|placeholder|change_?-?me|your[_\-]?|redacted|fake|mock|test"
    r"|todo|replace|insert|xxxx|\*\*\*|\.\.\.|1234|abcd|foobar|lorem|not_?-?a_?-?real"
    r"|notreal|demo|secret_?here|_here|-here",
    re.IGNORECASE,
)
_TEMPLATE = re.compile(r"^(?:\$|%\(|ENC\[|!vault|vault:|arn:|ref\+|op://|sm://)|\$\{|\{\{|<[^>]*>")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
_SCHEME = re.compile(r"^(?:bearer|basic|token|bot)\s+", re.IGNORECASE)
_LOCAL_HOST = re.compile(r"^(?:localhost|127\.|0\.0\.0\.0|\[?::1\]?$)|(?:^|\.)(?:example|test|"
                         r"invalid|local|localhost|internal)(?:\.|$)", re.IGNORECASE)  # fmt: skip
_KEY_BODY = re.compile(r"[A-Za-z0-9+/=]{48,}")
_TEXT_ASSIGN = re.compile(r"^\s*(?:export\s+)?[\"']?(?P<key>[A-Za-z_][\w.\-]*)[\"']?\s*[:=]\s*"
                          r"(?P<q>[\"']?)(?P<value>[^\"'\s#,;]+)")  # fmt: skip
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_BINARY_MIME = ("image/", "audio/", "video/", "application/pdf", "application/octet-stream")


class Secret(BaseModel):
    """One secret-looking value the PR adds. ``preview`` never holds the value itself."""

    path: str
    line: int | None
    where: str  # "line 12", "cell 4, output 1", or a key path such as "auth.token"
    rule: str
    label: str
    kind: Kind
    key: str | None = None
    preview: str


class Report(BaseModel):
    """Secrets added between two revisions, plus what moved, was removed or was skipped."""

    schema_version: str = SCHEMA
    base: str
    head: str
    files_scanned: int = 0
    added: list[Secret] = Field(default_factory=list)
    moved: int = 0  # the same value existed in the PR's files before; not new
    removed: int = 0  # values the PR deletes; still in history, so still leaked
    skipped: list[str] = Field(default_factory=list)
    fingerprint: str = ""

    def by_rule(self) -> dict[str, int]:
        """How many added secrets each rule found, most first."""
        return dict(Counter(s.rule for s in self.added).most_common())


@dataclass(frozen=True)
class Hit:
    """A match in one version of a file; ``digest`` identifies the value, not shown."""

    secret: Secret
    digest: str

    @property
    def key(self) -> tuple[str, str]:
        return (self.secret.rule, self.digest)


def file_kind(path: str) -> Kind | None:
    """The kind of data file ``path`` is, or None when this module doesn't read it."""
    p = PurePosixPath(path)
    name = p.name
    if name in LOCK_FILES or name.endswith(".lock"):
        return None
    if name == ".env" or name.startswith(".env.") or name.endswith(".env") or name in {
        "env.example", "env.sample", "env.template"}:  # fmt: skip
        return "env"
    suffix = p.suffix.lower()
    if suffix == ".ipynb":
        return "notebook"
    if suffix == ".har":
        return "capture"
    if suffix not in JSON_EXTS | YAML_EXTS | TEXT_EXTS | {".toml"}:
        return None
    parts = {part.lower() for part in p.parts[:-1]}
    if parts & FIXTURE_PARTS or re.search(r"fixture|mock|sample|example", name, re.IGNORECASE):
        return "fixture"
    return "data"


def entropy(value: str) -> float:
    """Shannon entropy in bits per character."""
    counts = Counter(value)
    return -sum(n / len(value) * math.log2(n / len(value)) for n in counts.values())


def is_placeholder(value: str) -> bool:
    """True for values that are plainly not real: templates, example words, repeats."""
    if len(set(value)) <= 4 or _TEMPLATE.search(value) or _UUID.match(value):
        return True
    return bool(_PLACEHOLDER_WORDS.search(value))


def looks_random(value: str) -> bool:
    """A value that could be a generated secret: long, mixed letters and digits, dense."""
    if len(value) < 16 or len(value) > 512 or any(c.isspace() for c in value):
        return False
    if not (any(c.isdigit() for c in value) and any(c.isalpha() for c in value)):
        return False
    if value.startswith(("http://", "https://", "/", "./", "~")):
        return False
    return entropy(value) >= 3.0 and not is_placeholder(value)


def secret_key(key: str) -> bool:
    """True when a key or header name says its value is a secret."""
    norm = _CAMEL.sub("_", key).lower().replace("-", "_").replace(".", "_").replace(" ", "_")
    norm = norm.strip("_")
    if not _SECRET_KEY.search(norm):
        return False
    return norm.rsplit("_", 1)[-1] not in _NOT_SECRET_SUFFIX


def private_key(text: str, header: re.Match[str]) -> str | None:
    """Header and body of a private key block, or None when no body follows the header
    (``-----BEGIN PRIVATE KEY-----...`` in docs). Escaped newlines and quotes are skipped."""
    tail = re.sub(r"\\[nr]|\s|[\"',]", "", text[header.end() : header.end() + 600])
    body = _KEY_BODY.match(tail)
    return header.group(0) + body.group(0)[:256] if body else None


def _preview(rule: Rule, value: str) -> str:
    if rule.id == "private-key":
        return value[: value.find("-----", 5) + 5]  # the header only
    shown = value[: rule.prefix] if rule.prefix and len(value) > rule.prefix + 8 else ""
    return f"{shown}… ({len(value)} chars)" if shown else f"*** ({len(value)} chars)"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()


def find_in_text(text: str) -> Iterator[tuple[Rule, int, str]]:
    """Known formats and passwords in URLs: (rule, offset, value) for every match."""
    for rule in RULES:
        for m in rule.pattern.finditer(text):
            value = private_key(text, m) if rule.id == "private-key" else m.group(0)
            if value and (rule.id == "private-key" or not is_placeholder(value)):
                yield rule, m.start(), value
    yield from _url_passwords(text)


def _url_passwords(text: str) -> Iterator[tuple[Rule, int, str]]:
    """Passwords in URLs to real hosts (not localhost, example or test domains)."""
    for m in URL_PASSWORD.pattern.finditer(text):
        value, host = m.group("value"), m.group("host")
        real_host = "." in host and not _LOCAL_HOST.search(host)
        if real_host and len(set(value)) >= 6 and not is_placeholder(value):
            yield URL_PASSWORD, m.start("value"), value


def named_value(key: str, value: str) -> str | None:
    """The secret in ``value`` when ``key`` names a secret and the value looks random."""
    if not secret_key(key):
        return None
    value = _SCHEME.sub("", value.strip()).strip("\"'")
    return value if looks_random(value) else None


def _line_of(raw: str, value: str) -> int | None:
    """Best-effort line in the raw file where a decoded value starts (for a private key,
    where its body starts: every header reads the same)."""
    if value.startswith("-----"):
        value = value[value.find("-----", 5) + 5 :]
    value = value.split("\n", 1)[0][:24]
    for probe in (value, json.dumps(value)[1:-1]):
        at = raw.find(probe) if probe else -1
        if at >= 0:
            return raw.count("\n", 0, at) + 1
    return None


Where = tuple[str | int, ...]  # a path into decoded data: keys and list indexes
Node = tuple[Where, str | None, Any]  # (path, nearest key, value)


def _walk(data: Any) -> Iterator[tuple[Where, str | None, str]]:
    """(path, nearest key, string) for every string in decoded data. Lists of strings
    (how notebooks store multi-line text) are joined; shared objects are visited once."""
    stack: list[Node] = [((), None, data)]
    seen: set[int] = set()
    while stack:
        path, key, node = stack.pop()
        if isinstance(node, str):
            yield path, key, node
        elif isinstance(node, dict | list) and id(node) not in seen:
            seen.add(id(node))
            stack.extend(_children(path, key, node))


def _children(path: Where, key: str | None, node: dict[Any, Any] | list[Any]) -> list[Node]:
    if isinstance(node, list):
        if _multiline(node):
            return [(path, key, "".join(node))]
        return [((*path, i), key, x) for i, x in reversed(list(enumerate(node)))]
    pair = node.get("name"), node.get("value")
    if isinstance(pair[0], str) and isinstance(pair[1], str):  # HAR headers, k8s env lists
        return [((*path, "value"), pair[0], pair[1])]
    return [((*path, str(k)), str(k), v) for k, v in reversed(list(node.items()))
            if not str(k).startswith(_BINARY_MIME)]  # fmt: skip


def _multiline(node: list[Any]) -> bool:
    """A notebook's multi-line string: strings that each end a line but the last."""
    if len(node) < 2 or not all(isinstance(x, str) for x in node):
        return False
    return all(x.endswith("\n") for x in node[:-1])


def _where(kind: Kind, path: Where) -> str:
    if kind == "notebook" and len(path) >= 2 and path[0] == "cells" and isinstance(path[1], int):
        where = f"cell {path[1] + 1}"
        if len(path) >= 4 and path[2] == "outputs" and isinstance(path[3], int):
            return f"{where}, output {path[3] + 1}"
        return f"{where}, {path[2]}" if len(path) >= 3 else where
    return ".".join(str(p) for p in path) or "document"


def _decode(path: str, text: str) -> Any:
    """Parsed data for structured formats; None when it isn't one or doesn't parse."""
    suffix = PurePosixPath(path).suffix.lower()
    try:
        if suffix in JSON_EXTS:
            return json.loads(text)
        if suffix in YAML_EXTS:
            docs = list(yaml.safe_load_all(text))
            return docs[0] if len(docs) == 1 else docs
        if suffix == ".toml":
            return tomllib.loads(text)
    except (ValueError, yaml.YAMLError, RecursionError):
        return None
    return None


def scan(path: str, text: str) -> list[Hit]:
    """Every secret-looking value in one version of a data file."""
    kind = file_kind(path)
    if kind is None:
        return []
    data = _decode(path, text)
    hits = _scan_text(path, kind, text) if data is None else _scan_data(path, kind, text, data)
    unique = {(h.secret.line, h.secret.where, h.key): h for h in hits}
    return sorted(unique.values(), key=lambda h: (h.secret.line or 0, h.secret.where, h.key))


def _hit(path: str, kind: Kind, rule: Rule, value: str, line: int | None, where: str,
         key: str | None = None) -> Hit:  # fmt: skip
    secret = Secret(path=path, line=line, where=where, rule=rule.id, label=rule.label,
                    kind=kind, key=key, preview=_preview(rule, value))  # fmt: skip
    return Hit(secret=secret, digest=_digest(value))


def _scan_text(path: str, kind: Kind, text: str) -> list[Hit]:
    hits = []
    for rule, offset, value in find_in_text(text):
        line = text.count("\n", 0, offset) + 1
        hits.append(_hit(path, kind, rule, value, line, f"line {line}"))
    for number, raw in enumerate(text.splitlines(), start=1):
        m = _TEXT_ASSIGN.match(raw)
        named = named_value(m["key"], m["value"]) if m else None
        if m and named and not any(h.secret.line == number for h in hits):
            hits.append(_hit(path, kind, NAMED, named, number, f"line {number}", m["key"]))
    return hits


def _scan_data(path: str, kind: Kind, raw: str, data: Any) -> list[Hit]:
    hits = []
    for where_path, key, string in _walk(data):
        where = _where(kind, where_path)
        found = list(find_in_text(string))
        for rule, _, value in found:
            hits.append(_hit(path, kind, rule, value, _line_of(raw, value), where, key))
        named = None if found or key is None else named_value(key, string)
        if named:
            hits.append(_hit(path, kind, NAMED, named, _line_of(raw, named), where, key))
    return hits


def _read(repo: Path, rev: str, path: str) -> str | None:
    """The file at ``rev`` as text; None if absent. ValueError if too large or binary."""
    if not gitutil.exists_at(repo, rev, path):
        return None
    size = int(gitutil.run_git(repo, "cat-file", "-s", f"{rev}:{path}").strip() or 0)
    if size > MAX_BYTES:
        raise ValueError(f"{size} bytes, over {MAX_BYTES}")
    blob = subprocess.run(["git", "-C", str(repo), "cat-file", "blob", f"{rev}:{path}"],
                          capture_output=True, check=True).stdout  # fmt: skip
    if b"\0" in blob[:8000]:
        raise ValueError("binary")
    return blob.decode("utf-8", errors="replace")


def collect(repo: Path, base: str, head: str = "HEAD", merge_base: bool = True) -> Report:
    """The secrets a PR adds in data files between ``base`` (or its merge base) and ``head``."""
    repo = repo.resolve()
    head_sha = gitutil.resolve(repo, head)
    base_sha = gitutil.resolve(repo, base)
    if merge_base:
        base_sha = gitutil.merge_base(repo, base_sha, head_sha)
    paths = sorted(set(gitutil.changed_files(repo, base_sha, head_sha))
                   | set(gitutil.deleted_files(repo, base_sha, head_sha)))  # fmt: skip
    report = Report(base=base_sha, head=head_sha)
    before: list[Hit] = []
    after: list[Hit] = []
    for path in (p for p in paths if file_kind(p)):
        try:
            old, new = _read(repo, base_sha, path), _read(repo, head_sha, path)
        except (ValueError, subprocess.CalledProcessError, gitutil.GitError) as exc:
            report.skipped.append(f"{path} ({exc})")
            continue
        report.files_scanned += 1
        before += scan(path, old) if old is not None else []
        after += scan(path, new) if new is not None else []
    return compare(report, before, after)


def compare(report: Report, before: list[Hit], after: list[Hit]) -> Report:
    """Fill ``report``: a head hit is added only while the head holds more of that value
    than the base did across the PR's files; the rest moved. Sets the fingerprint."""
    old = Counter(h.key for h in before)
    new = Counter(h.key for h in after)
    spare = {key: new[key] - old[key] for key in new if new[key] > old[key]}
    report.removed = sum(old[key] - new[key] for key in old if old[key] > new[key])
    for hit in after:
        if spare.get(hit.key, 0) <= 0:
            report.moved += 1
            continue
        spare[hit.key] -= 1
        report.added.append(hit.secret)
    body = report.model_dump(exclude={"fingerprint"})
    report.fingerprint = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    return report


def summary(report: Report) -> str:
    """One line, e.g. ``2 added (1 aws-access-key-id, 1 private-key); 0 moved; 1 removed``."""
    if not report.added:
        return f"none added in {report.files_scanned} data file(s) ({report.removed} removed)"
    rules = ", ".join(f"{n} {r}" for r, n in report.by_rule().items())
    return f"{len(report.added)} added ({rules}); {report.moved} moved; {report.removed} removed"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("`", "'").replace("\n", " ")


def markdown(report: Report) -> str:
    """The scorecard section; empty when the PR adds no secret-looking value."""
    if not report.added:
        return ""
    lines = [
        "\n### Secrets in data files (informational)\n",
        f"This PR adds **{len(report.added)}** secret-looking value(s) in notebooks, env "
        "files, fixtures or other data files, where secret scanners are often configured "
        "off or read the encoded text poorly. Not scored or gated. If one is real, revoke it "
        "first, then remove it: the branch history keeps it.\n",
        "| Where | File | Found | Key | Value |",
        "|---|---|---|---|---|",
    ]
    for s in report.added[:MAX_ROWS]:
        where = f"{s.path}:{s.line}" if s.line else s.path
        lines.append(f"| `{_cell(where)}` ({_cell(s.where)}) | {KIND_LABEL[s.kind]} | "
                     f"{s.label} | {_cell(s.key or '')} | {_cell(s.preview)} |")  # fmt: skip
    if len(report.added) > MAX_ROWS:
        lines.append(f"\n…and {len(report.added) - MAX_ROWS} more (`forge data-secrets --json`).")
    if report.skipped:
        lines.append(f"\nNot read: {', '.join(report.skipped[:10])}.")
    return "\n".join(lines) + "\n"
