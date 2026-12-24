"""Read a repository's own linter configs, without running any of them.

``read`` looks at the tree at one revision and returns what each config says, as
``Setting`` records that name their source file and key. It understands:

* ruff: ``.ruff.toml``, ``ruff.toml`` or ``[tool.ruff]`` in ``pyproject.toml`` (the first
  one ruff itself would use), and ``project.requires-python`` for the target version;
* ESLint: legacy ``.eslintrc.json``/``.eslintrc``/``.eslintrc.yaml``/``.eslintrc.yml`` and
  ``package.json``'s ``eslintConfig``. JavaScript configs (flat ``eslint.config.*`` and
  ``.eslintrc.js``/``.cjs``) are reported as present but never loaded, since loading
  them would execute them;
* golangci-lint: ``.golangci.yml``/``.yaml``/``.toml``/``.json``, v1 and v2 layouts;
* clippy: ``clippy.toml``/``.clippy.toml`` and ``[lints]`` in ``Cargo.toml``;
* clang-tidy: ``.clang-tidy`` (``Checks`` and ``CheckOptions``).

Only configs at the repository root are read; nested ones are listed as present. Nothing
here decides what Forge adopts: ``forge.adopt`` does, against Forge's standards. Malformed
files are reported, never raised.
"""

from __future__ import annotations

import json
import re
import subprocess
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal

import yaml

Kind = Literal[
    "line-length",  # maximum line length
    "target-version",  # the language version the linter targets
    "ignore",  # codes switched off everywhere
    "per-file-ignore",  # codes switched off for a path pattern
    "select",  # an explicit selection: what it leaves out is switched off
    "tool-off",  # a whole tool switched off (golangci-lint without govet)
    "other-tool",  # another linter switched off (golangci-lint's errcheck, …)
    "complexity",  # a complexity threshold
    "naming",  # a naming rule or setting
    "native",  # a setting the pinned tool reads from the file itself
    "not-followed",  # a reference Forge doesn't follow (extends, path regexes)
]
Semantics = Literal["prefix", "glob", "exact"]
FileStatus = Literal["read", "not-read", "malformed"]

MAX_BYTES = 1_000_000
SKIP_DIRS = ("node_modules", "vendor", "third_party", ".git", "target", "build", "dist")

RUFF = (".ruff.toml", "ruff.toml", "pyproject.toml")
ESLINT_FLAT = tuple(f"eslint.config.{ext}" for ext in ("js", "mjs", "cjs", "ts", "mts", "cts"))
ESLINT_JS = (".eslintrc.js", ".eslintrc.cjs")
ESLINT_DATA = (".eslintrc.yaml", ".eslintrc.yml", ".eslintrc.json", ".eslintrc")
GOLANGCI = (".golangci.yml", ".golangci.yaml", ".golangci.toml", ".golangci.json")
CLIPPY = ("clippy.toml", ".clippy.toml")
CLANG_TIDY = (".clang-tidy",)
ROOT_NAMES = (
    *RUFF,
    *ESLINT_FLAT,
    *ESLINT_JS,
    *ESLINT_DATA,
    "package.json",
    *GOLANGCI,
    *CLIPPY,
    "Cargo.toml",
    *CLANG_TIDY,
)
# Config files worth noting when they sit below the root (pyproject/package/Cargo files
# are too common there to mean a lint config).
NESTED_NAMES = (
    ".ruff.toml",
    "ruff.toml",
    *ESLINT_FLAT,
    *ESLINT_JS,
    *ESLINT_DATA,
    *GOLANGCI,
    *CLIPPY,
    *CLANG_TIDY,
)

ESLINT_NAMING = {"camelcase", "id-match", "new-cap", "@typescript-eslint/naming-convention"}
CLIPPY_GROUPS = {
    "all",
    "correctness",
    "suspicious",
    "style",
    "complexity",
    "perf",
    "pedantic",
    "restriction",
    "nursery",
    "cargo",
}


@dataclass
class Setting:
    """One thing a linter config says, with where it says it."""

    language: str
    linter: str
    source: str  # file path, relative to the repo root
    key: str  # the key as written in that file
    value: Any
    kind: Kind
    codes: list[str] = field(default_factory=list)  # for ignore, per-file-ignore, select
    semantics: Semantics = "exact"  # how the codes match: ruff prefixes, globs, names
    pattern: str | None = None  # the path pattern of a per-file ignore, as Forge globs


@dataclass
class ConfigFile:
    path: str
    linter: str
    status: FileStatus
    note: str = ""


@dataclass
class LintConfigs:
    revision: str
    files: list[ConfigFile] = field(default_factory=list)
    settings: list[Setting] = field(default_factory=list)

    def note(self, path: str, linter: str, status: FileStatus, note: str = "") -> None:
        self.files.append(ConfigFile(path, linter, status, note))


class Malformed(ValueError):
    """A config file that doesn't parse, or doesn't have the shape its tool expects."""


# --- reading the tree ---------------------------------------------------------------


def _git(repo: Path, *args: str, data: bytes | None = None) -> bytes:
    return subprocess.run(
        ["git", "-C", str(repo), *args], input=data, capture_output=True, check=True
    ).stdout


def candidates(paths: list[str]) -> tuple[list[str], list[str]]:
    """(root config files, nested config files) among the tree's ``paths``."""
    root: list[str] = []
    nested: list[str] = []
    for path in paths:
        parts = PurePosixPath(path).parts
        if len(parts) == 1:
            if path in ROOT_NAMES:
                root.append(path)
        elif parts[-1] in NESTED_NAMES and not any(p in SKIP_DIRS for p in parts[:-1]):
            nested.append(path)
    return sorted(root), sorted(nested)


def _texts(repo: Path, rev: str, paths: list[str]) -> dict[str, str]:
    """File contents at ``rev`` (files over ``MAX_BYTES`` are left out)."""
    out: dict[str, str] = {}
    if not paths:
        return out
    raw = _git(repo, "cat-file", "--batch", data="".join(f"{rev}:{p}\n" for p in paths).encode())
    pos = 0
    for path in paths:
        end = raw.index(b"\n", pos)
        header = raw[pos:end].split()
        pos = end + 1
        if len(header) < 3 or header[1] != b"blob":
            continue
        size = int(header[2])
        if size <= MAX_BYTES:
            out[path] = raw[pos : pos + size].decode("utf-8", "replace")
        pos += size + 1
    return out


def read(repo: Path, rev: str = "HEAD") -> LintConfigs:
    """Every linter config at the root of ``rev``, parsed; nested ones listed."""
    sha = _git(repo, "rev-parse", "--verify", f"{rev}^{{commit}}").decode().strip()
    listing = _git(repo, "ls-tree", "-r", "--name-only", "-z", sha).decode("utf-8", "replace")
    root, nested = candidates([p for p in listing.split("\0") if p])
    return parse(_texts(repo, sha, root), nested, sha)


def parse(
    texts: dict[str, str], nested: list[str] | None = None, revision: str = ""
) -> LintConfigs:
    """Parse root config files given as ``{path: text}``."""
    out = LintConfigs(revision=revision)
    _ruff(texts, out)
    _eslint(texts, out)
    _golangci(texts, out)
    _clippy(texts, out)
    _clang_tidy(texts, out)
    for path in nested or []:
        out.note(
            path,
            _linter_of(PurePosixPath(path).name),
            "not-read",
            f"nested config: applies only below {PurePosixPath(path).parent}/; "
            "Forge reads root configs only",
        )
    out.files.sort(key=lambda f: f.path)
    return out


def _linter_of(name: str) -> str:
    if name in RUFF:
        return "ruff"
    if name in GOLANGCI:
        return "golangci-lint"
    if name in CLIPPY:
        return "clippy"
    if name in CLANG_TIDY:
        return "clang-tidy"
    return "eslint"


def _first_line(error: Exception) -> str:
    return (str(error).strip().splitlines() or [type(error).__name__])[0][:200]


def _toml(text: str) -> dict[str, Any]:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise Malformed(_first_line(e)) from e


def _yaml(text: str) -> Any:
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise Malformed(_first_line(e)) from e


def _table(value: Any, where: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise Malformed(f"{where} should be a table")
    return value


def _strings(value: Any, where: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if not isinstance(value, list) or not all(isinstance(v, str | int) for v in value):
        raise Malformed(f"{where} should be a list of names")
    return [str(v) for v in value]


# --- ruff ---------------------------------------------------------------------------


def _python_minor(spec: str) -> int | None:
    """The lowest Python 3 minor version a requires-python specifier allows."""
    minors = [int(m) for m in re.findall(r"(?:>=|~=|==|>)\s*3\.(\d+)", spec)]
    return min(minors) if minors else None


def _ruff(texts: dict[str, str], out: LintConfigs) -> None:
    chosen: str | None = None
    pyproject: dict[str, Any] = {}
    for name in RUFF:
        if name not in texts:
            continue
        try:
            data = _toml(texts[name])
        except Malformed as e:
            out.note(name, "ruff", "malformed", str(e))
            if chosen is None and name != "pyproject.toml":
                chosen = name  # ruff would stop here too
            continue
        if name == "pyproject.toml":
            pyproject = data
            tool = data.get("tool", {}).get("ruff") if isinstance(data.get("tool"), dict) else None
            if tool is None:
                continue
        else:
            tool = data
        if chosen is not None:
            out.note(name, "ruff", "not-read", f"ruff uses {chosen} first")
            continue
        chosen = name
        prefix = "tool.ruff." if name == "pyproject.toml" else ""
        try:
            _ruff_settings(name, prefix, _table(tool, "ruff settings"), out)
        except Malformed as e:
            out.note(name, "ruff", "malformed", str(e))
            out.settings = [s for s in out.settings if s.source != name]
            continue
        out.note(name, "ruff", "read")
    # ruff infers target-version from requires-python when the config doesn't set one
    if not any(s.kind == "target-version" for s in out.settings):
        project = pyproject.get("project")
        spec = project.get("requires-python") if isinstance(project, dict) else None
        minor = _python_minor(spec) if isinstance(spec, str) else None
        if minor is not None:
            out.settings.append(
                Setting(
                    "python",
                    "ruff",
                    "pyproject.toml",
                    "project.requires-python",
                    spec,
                    "target-version",
                    codes=[f"py3{minor}"],
                )
            )
            if not any(f.path == "pyproject.toml" for f in out.files):
                out.note("pyproject.toml", "ruff", "read", "requires-python only")


def _ruff_settings(name: str, prefix: str, tool: dict[str, Any], out: LintConfigs) -> None:
    lint = _table(tool.get("lint"), f"{prefix}lint")

    def get(key: str) -> tuple[str, Any]:
        """A lint setting from ``lint.<key>``, else the older top-level ``<key>``."""
        dotted = key.split(".")
        for where, table in ((f"{prefix}lint.", lint), (prefix, tool)):
            value: Any = table
            for part in dotted:
                value = value.get(part) if isinstance(value, dict) else None
            if value is not None:
                return where + key, value
        return "", None

    def add(key: str, value: Any, kind: Kind, **kw: Any) -> None:
        out.settings.append(Setting("python", "ruff", name, key, value, kind, **kw))

    if (extend := tool.get("extend")) is not None:
        add(f"{prefix}extend", extend, "not-followed")
    length = tool.get("line-length")
    if length is not None:
        if not isinstance(length, int) or length <= 0:
            raise Malformed(f"{prefix}line-length should be a positive number")
        add(f"{prefix}line-length", length, "line-length")
    key, value = get("pycodestyle.max-line-length")
    if value is not None:
        if not isinstance(value, int) or value <= 0:
            raise Malformed(f"{key} should be a positive number")
        add(key, value, "line-length", codes=["E501"])
    target = tool.get("target-version")
    if target is not None:
        if not isinstance(target, str) or not re.fullmatch(r"py3\d{1,2}", target):
            raise Malformed(f"{prefix}target-version should look like py39")
        add(f"{prefix}target-version", target, "target-version", codes=[target])
    for setting in ("ignore", "extend-ignore"):
        key, value = get(setting)
        if value is not None:
            add(key, value, "ignore", codes=_strings(value, key), semantics="prefix")
    key, value = get("select")
    if value is not None:
        _, extra = get("extend-select")
        codes = _strings(value, key) + _strings(extra, "extend-select")
        add(key, value, "select", codes=codes, semantics="prefix")
    for setting in ("per-file-ignores", "extend-per-file-ignores"):
        key, value = get(setting)
        for pattern, codes in sorted(_table(value, key).items()):
            add(
                f"{key}.{pattern}",
                codes,
                "per-file-ignore",
                codes=_strings(codes, f"{key}.{pattern}"),
                semantics="prefix",
                pattern=pattern,
            )
    key, value = get("mccabe.max-complexity")
    if value is not None:
        add(key, value, "complexity")
    key, value = get("pep8-naming")
    for option, setting_value in sorted(_table(value, key).items()):
        add(f"{key}.{option}", setting_value, "naming")


# --- ESLint -------------------------------------------------------------------------


def _strip_json_comments(text: str) -> str:
    """JSON with ``//`` and ``/* */`` comments (as ESLint allows) as plain JSON."""
    out: list[str] = []
    i, n, in_string = 0, len(text), False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
            out.append(ch)
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        else:
            out.append(ch)
        i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))  # trailing commas


def _eslintrc(name: str, text: str) -> dict[str, Any]:
    if name.endswith((".yaml", ".yml")):
        data = _yaml(text)
    else:
        try:
            data = json.loads(_strip_json_comments(text))
        except json.JSONDecodeError as e:
            if name.endswith(".json"):
                raise Malformed(_first_line(e)) from e
            data = _yaml(text)  # a bare .eslintrc may be YAML
    return _table(data, "ESLint config")


def _level(value: Any) -> Any:
    return value[0] if isinstance(value, list) and value else value


def _is_off(value: Any) -> bool:
    return _level(value) in ("off", 0, "0")


def _eslint_glob(pattern: str) -> str:
    """An eslintrc ``overrides`` pattern as a Forge glob (slash-less ones match anywhere)."""
    pattern = pattern.removeprefix("./")
    return pattern if "/" in pattern else f"**/{pattern}"


MAX_BRACE_PATTERNS = 256  # a ``files`` entry that expands to more is refused as malformed
MAX_BRACES = 64  # and one with more braces than this (each nests the expansion a level)


def _brace_group(pattern: str, start: int) -> tuple[int, list[str]] | None:
    """The ``{...}`` group opening at ``start``: (index of its ``}``, its top-level
    alternatives), or None when it doesn't close or has no top-level comma (then minimatch
    reads the brace as a plain character)."""
    parts: list[str] = []
    depth, cut, i = 0, start + 1, start
    while i < len(pattern):
        ch = pattern[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                parts.append(pattern[cut:i])
                return (i, parts) if len(parts) > 1 else None
        elif ch == "," and depth == 1:
            parts.append(pattern[cut:i])
            cut = i + 1
        i += 1
    return None


def _first_group(pattern: str) -> tuple[int, int, list[str]] | None:
    """The first expandable ``{...}`` group: (start, end, alternatives), or None."""
    i = 0
    while i < len(pattern):
        if pattern[i] == "\\":
            i += 2
            continue
        if pattern[i] == "{" and (group := _brace_group(pattern, i)) is not None:
            return i, *group
        i += 1
    return None


def _expand_braces(pattern: str) -> list[str]:
    """``{a,b}`` alternatives expanded, nested ones too, as minimatch does before it matches
    (``*.{ts,tsx}`` is ``*.ts`` and ``*.tsx``). Forge's globs have no braces, so without
    this such a pattern would match nothing. Ranges (``{1..3}``) are kept as written."""
    found = _first_group(pattern)
    if found is None:
        return [pattern]
    start, end, alternatives = found
    head, tail = pattern[:start], pattern[end + 1 :]
    out: list[str] = []
    for alternative in alternatives:
        out += [head + rest for rest in _expand_braces(alternative + tail)]
        if len(out) > MAX_BRACE_PATTERNS:
            raise Malformed(f"{pattern[:60]!r} expands to over {MAX_BRACE_PATTERNS} patterns")
    return list(dict.fromkeys(out))


def _eslint_globs(pattern: str) -> list[str]:
    """An eslintrc ``overrides`` pattern as the Forge globs that match what it matches."""
    if pattern.count("{") > MAX_BRACES:
        raise Malformed(f"{pattern[:60]!r} has over {MAX_BRACES} braces")
    return list(dict.fromkeys(_eslint_glob(p) for p in _expand_braces(pattern)))


def _eslint(texts: dict[str, str], out: LintConfigs) -> None:
    flat = [n for n in ESLINT_FLAT if n in texts]
    for name in flat:
        out.note(name, "eslint", "not-read", "JavaScript config: Forge never runs it")
    js = [n for n in ESLINT_JS if n in texts]
    for name in js:
        out.note(name, "eslint", "not-read", "JavaScript config: Forge never runs it")
    data_files = [n for n in ESLINT_DATA if n in texts]
    package: dict[str, Any] | None = None
    if "package.json" in texts:
        try:
            pkg = json.loads(texts["package.json"])
        except json.JSONDecodeError:
            pkg = None  # not ours to report: package.json is more than a lint config
        if isinstance(pkg, dict) and isinstance(pkg.get("eslintConfig"), dict):
            package = pkg["eslintConfig"]
            data_files.append("package.json")
    used: str | None = None
    for name in data_files:
        if flat:
            out.note(
                name,
                "eslint",
                "not-read",
                f"{flat[0]} takes precedence (ESLint 9 uses the flat config)",
            )
            continue
        first = js[0] if js else used
        if first is not None:
            out.note(name, "eslint", "not-read", f"ESLint uses {first} first")
            continue
        used = name
        try:
            config = package if name == "package.json" else _eslintrc(name, texts[name])
            _eslint_settings(
                name, "eslintConfig." if name == "package.json" else "", config or {}, out
            )
        except Malformed as e:
            out.note(name, "eslint", "malformed", str(e))
            out.settings = [s for s in out.settings if s.source != name]
            continue
        out.note(name, "eslint", "read")


def _eslint_settings(name: str, prefix: str, config: dict[str, Any], out: LintConfigs) -> None:
    def add(key: str, value: Any, kind: Kind, **kw: Any) -> None:
        out.settings.append(Setting("typescript", "eslint", name, key, value, kind, **kw))

    extends = config.get("extends")
    if extends:
        add(f"{prefix}extends", extends, "not-followed")

    def rules(where: str, table: Any, pattern: str | None) -> None:
        for rule, value in sorted(_table(table, where).items()):
            key = f"{where}.{rule}"
            if _is_off(value):
                if rule in ESLINT_NAMING:
                    add(key, value, "naming", codes=[rule])
                elif pattern is None:
                    add(key, value, "ignore", codes=[rule])
                else:
                    add(key, value, "per-file-ignore", codes=[rule], pattern=pattern)
            elif pattern is None and rule == "max-len":
                add(key, value, "line-length")
            elif pattern is None and rule == "complexity":
                add(key, value, "complexity")
            elif pattern is None and rule in ESLINT_NAMING:
                add(key, value, "naming")

    rules(f"{prefix}rules", config.get("rules"), None)
    overrides = config.get("overrides") or []
    if not isinstance(overrides, list):
        raise Malformed(f"{prefix}overrides should be a list")
    for i, override in enumerate(overrides):
        override = _table(override, f"{prefix}overrides[{i}]")
        for pattern in _strings(override.get("files"), f"{prefix}overrides[{i}].files"):
            for glob in _eslint_globs(pattern):
                rules(f"{prefix}overrides[{i}].rules", override.get("rules"), glob)


# --- golangci-lint ------------------------------------------------------------------


def _golangci(texts: dict[str, str], out: LintConfigs) -> None:
    used: str | None = None
    for name in GOLANGCI:
        if name not in texts:
            continue
        if used is not None:
            out.note(name, "golangci-lint", "not-read", f"golangci-lint uses {used} first")
            continue
        used = name
        try:
            if name.endswith(".toml"):
                data = _toml(texts[name])
            elif name.endswith(".json"):
                try:
                    data = json.loads(texts[name])
                except json.JSONDecodeError as e:
                    raise Malformed(_first_line(e)) from e
            else:
                data = _yaml(texts[name])
            _golangci_settings(name, _table(data, "golangci-lint config"), out)
        except Malformed as e:
            out.note(name, "golangci-lint", "malformed", str(e))
            out.settings = [s for s in out.settings if s.source != name]
            continue
        out.note(name, "golangci-lint", "read")


def _golangci_settings(name: str, data: dict[str, Any], out: LintConfigs) -> None:
    def add(key: str, value: Any, kind: Kind, **kw: Any) -> None:
        out.settings.append(Setting("go", "golangci-lint", name, key, value, kind, **kw))

    v2 = str(data.get("version", "")).startswith("2")
    linters = _table(data.get("linters"), "linters")
    enabled = _strings(linters.get("enable"), "linters.enable")
    disabled = _strings(linters.get("disable"), "linters.disable")
    settings_key = "linters.settings" if v2 else "linters-settings"
    settings = _table(linters.get("settings") if v2 else data.get("linters-settings"), settings_key)
    if v2:
        default = linters.get("default", "standard")
        govet_off = "govet" in disabled or (default in ("none", "fast") and "govet" not in enabled)
        off_key = "linters.disable" if "govet" in disabled else "linters.default"
    else:
        none = bool(linters.get("disable-all"))
        govet_off = "govet" in disabled or (none and "govet" not in enabled)
        off_key = "linters.disable" if "govet" in disabled else "linters.disable-all"
    if govet_off:
        add(off_key, "govet", "tool-off", codes=["govet"])
    for linter in sorted(set(disabled) - {"govet"}):
        add("linters.disable", linter, "other-tool", codes=[linter])
    govet = _table(settings.get("govet"), f"{settings_key}.govet")
    off = _strings(govet.get("disable"), f"{settings_key}.govet.disable")
    if off:
        add(f"{settings_key}.govet.disable", off, "ignore", codes=off)
    if govet.get("disable-all") and not govet.get("enable-all"):
        on = _strings(govet.get("enable"), f"{settings_key}.govet.enable")
        add(f"{settings_key}.govet.disable-all", True, "select", codes=on)
    for linter, option in (("lll", "line-length"),):
        value = _table(settings.get(linter), f"{settings_key}.{linter}").get(option)
        if value is not None:
            add(f"{settings_key}.{linter}.{option}", value, "line-length")
    for linter, option in (
        ("gocyclo", "min-complexity"),
        ("gocognit", "min-complexity"),
        ("cyclop", "max-complexity"),
    ):
        value = _table(settings.get(linter), f"{settings_key}.{linter}").get(option)
        if value is not None:
            add(f"{settings_key}.{linter}.{option}", value, "complexity")
    issues = _table(data.get("issues"), "issues")
    exclusions = _table(linters.get("exclusions"), "linters.exclusions") if v2 else {}
    rules = exclusions.get("rules") if v2 else issues.get("exclude-rules")
    if rules:
        key = "linters.exclusions.rules" if v2 else "issues.exclude-rules"
        add(key, f"{len(rules) if isinstance(rules, list) else 1} rule(s)", "not-followed")


# --- clippy -------------------------------------------------------------------------


def _clippy(texts: dict[str, str], out: LintConfigs) -> None:
    used: str | None = None
    for name in CLIPPY:
        if name not in texts:
            continue
        if used is not None:
            out.note(name, "clippy", "not-read", f"clippy uses {used} first")
            continue
        used = name
        try:
            data = _toml(texts[name])
        except Malformed as e:
            out.note(name, "clippy", "malformed", str(e))
            continue
        for key, value in sorted(data.items()):
            kind: Kind = "complexity" if "complexity" in key else "native"
            out.settings.append(Setting("rust", "clippy", name, key, value, kind))
        out.note(name, "clippy", "read")
    if "Cargo.toml" not in texts:
        return
    try:
        cargo = _toml(texts["Cargo.toml"])
        found = _cargo_lints(cargo, out)
    except Malformed as e:
        out.note("Cargo.toml", "clippy", "malformed", str(e))
        out.settings = [s for s in out.settings if s.source != "Cargo.toml"]
        return
    if found:
        out.note("Cargo.toml", "clippy", "read", "[lints] tables")


def _cargo_lints(cargo: dict[str, Any], out: LintConfigs) -> bool:
    tables: list[tuple[str, Any]] = [("lints", cargo.get("lints"))]
    workspace = cargo.get("workspace")
    if isinstance(workspace, dict):
        tables.append(("workspace.lints", workspace.get("lints")))
    found = False
    for where, lints in tables:
        lints = _table(lints, where)
        for tool in ("clippy", "rust"):
            for lint, value in sorted(_table(lints.get(tool), f"{where}.{tool}").items()):
                found = True
                level = value.get("level") if isinstance(value, dict) else value
                if level != "allow":
                    continue  # warn, deny and forbid only tighten
                name = lint.replace("-", "_")
                code = f"clippy::{name}" if tool == "clippy" else name
                out.settings.append(
                    Setting(
                        "rust",
                        "clippy",
                        "Cargo.toml",
                        f"{where}.{tool}.{lint}",
                        value,
                        "ignore",
                        codes=[code],
                    )
                )
    return found


# --- clang-tidy ---------------------------------------------------------------------


def _clang_tidy(texts: dict[str, str], out: LintConfigs) -> None:
    name = ".clang-tidy"
    if name not in texts:
        return
    try:
        data = _table(_yaml(texts[name]), "clang-tidy config")
        _clang_tidy_settings(name, data, out)
    except Malformed as e:
        out.note(name, "clang-tidy", "malformed", str(e))
        out.settings = [s for s in out.settings if s.source != name]
        return
    out.note(name, "clang-tidy", "read")


def _clang_tidy_settings(name: str, data: dict[str, Any], out: LintConfigs) -> None:
    def add(key: str, value: Any, kind: Kind, **kw: Any) -> None:
        out.settings.append(Setting("cpp", "clang-tidy", name, key, value, kind, **kw))

    checks = data.get("Checks")
    if isinstance(checks, list):
        entries = [str(c).strip() for c in checks]
    elif isinstance(checks, str):
        entries = [c.strip() for c in checks.replace("\n", ",").split(",")]
    elif checks is None:
        entries = []
    else:
        raise Malformed("Checks should be a string or a list")
    entries = [e for e in entries if e]
    if entries and entries[0] == "-*":
        add(
            "Checks",
            checks,
            "select",
            codes=[e for e in entries[1:] if not e.startswith("-")],
            semantics="glob",
        )
    negative = [e[1:] for e in entries if e.startswith("-") and e != "-*"]
    if negative:
        add("Checks", checks, "ignore", codes=negative, semantics="glob")
    options = data.get("CheckOptions")
    if isinstance(options, list):
        pairs = []
        for item in options:
            item = _table(item, "CheckOptions entry")
            pairs.append((str(item.get("key", "")), item.get("value")))
    else:
        pairs = [(str(k), v) for k, v in _table(options, "CheckOptions").items()]
    # by key alone: a key listed twice may carry values that don't compare (25 and '30')
    for key, value in sorted(pairs, key=lambda pair: pair[0]):
        kind: Kind = "native"
        if "cognitive-complexity" in key:
            kind = "complexity"
        elif "identifier-naming" in key:
            kind = "naming"
        add(f"CheckOptions.{key}", value, kind)
