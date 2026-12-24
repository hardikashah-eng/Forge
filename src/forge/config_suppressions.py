"""Suppressions a PR sets in tool configuration, not in the code.

Inline markers (``# noqa``, ``// eslint-disable``) are one way to make findings
disappear; the other is the linter's own config: a rule added to ruff's
``per-file-ignores``, an ESLint rule set to ``"off"``, ``strict: false`` in
``tsconfig.json``, a ``-bugprone-*`` on a ``.clang-tidy`` ``Checks`` line,
``ignore_errors = true`` for a mypy module, ``allow`` for a Cargo lint. ``collect``
reads the config files a PR changes at both revisions and lists every setting the PR
loosens. The list is **evidence: never scored, never gated and never part of a
scorecard's fingerprint.**

Each loosening says what it ``reaches``:

* ``compliance``: Forge's own Compliance run reads this file (``tsconfig.json`` for
  tsc; ``Cargo.toml`` lints and ``clippy.toml`` for clippy; ``.clang-tidy``
  ``CheckOptions``), so the PR changes what Forge itself reports;
* ``security-sarif``: a security scanner's setting (Bandit, gosec, a security rule).
  If the repo's CI runs that scanner and hands its SARIF to the gate, the Security
  score sees fewer findings;
* ``repo-ci``: only the repo's own CI, because Forge runs that tool with the reviewed
  standards file instead (ruff and mypy in isolated mode, ESLint with Forge's config).

Configs are read as data with ``tomllib``, ``json``, ``yaml.safe_load`` and
``configparser``. Nothing from the PR runs: JavaScript configs (``eslint.config.js``)
are listed as changed but never loaded. Only files the PR changes are read, so a
setting is compared with the same setting in the base revision of any changed file.
"""

from __future__ import annotations

import configparser
import json
import math
import re
import tomllib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from forge import gitutil

Category = Literal["security", "lint", "type", "coverage"]
Reach = Literal["compliance", "security-sarif", "repo-ci"]
Kind = Literal[
    "ignore",  # rules switched off where the config applies
    "per-file-ignore",  # rules switched off for a path pattern or module
    "deselect",  # rules, linters or presets no longer selected
    "exclude",  # paths no longer checked at all
    "level",  # a strictness setting or rule level relaxed
    "threshold",  # a numeric limit loosened
    "option",  # a checker option changed in a direction Forge can't tell
]

MAX_BYTES = 1_000_000

RUFF_FILES = frozenset({"ruff.toml", ".ruff.toml"})
INI_FILES = frozenset(
    {"setup.cfg", "tox.ini", ".flake8", "mypy.ini", ".mypy.ini", ".pylintrc", "pylintrc",
     ".coveragerc"}
)  # fmt: skip
ESLINT_DATA = frozenset({".eslintrc", ".eslintrc.json", ".eslintrc.yaml", ".eslintrc.yml"})
ESLINT_JS = frozenset(
    {"eslint.config.js", "eslint.config.mjs", "eslint.config.cjs", "eslint.config.ts",
     "eslint.config.mts", "eslint.config.cts", ".eslintrc.js", ".eslintrc.cjs"}
)  # fmt: skip
GOLANGCI = frozenset({".golangci.yml", ".golangci.yaml", ".golangci.json", ".golangci.toml"})
CLIPPY = frozenset({"clippy.toml", ".clippy.toml"})
_TSCONFIG = re.compile(r"^(?:tsconfig(?:\.[\w.-]+)?|jsconfig)\.json$")

# Defaults used when a setting is missing at one revision: (shown, rank). Higher rank is
# looser. Settings with no entry here are compared only when both revisions set them.
_DEFAULTS: dict[tuple[str, str], tuple[str, float]] = {
    ("ruff", "line-length"): ("88", 88),
    ("flake8", "max-line-length"): ("79", 79),
    ("pyright", "typeCheckingMode"): ("standard", 1),
    ("coverage", "fail_under"): ("0", 0),
    ("mypy", "strict"): ("false", 1),
    ("mypy", "follow_imports"): ("normal", 0),
    ("golangci-lint", "linters.default"): ("standard", 1),
}
_INHERITED = math.nan  # rank of a setting a config inherits from one it extends


def _default(tool: str, setting: str) -> tuple[str, float] | None:
    """The value a tool uses when no config sets ``setting``, if Forge knows it."""
    if (tool, setting) in _DEFAULTS:
        return _DEFAULTS[(tool, setting)]
    if tool == "tsc" and setting in ("strict", *_TS_STRICT, *_TS_CHECKS):
        return ("false", 1)
    if tool == "mypy" and setting in _MYPY_CHECKS:
        return ("true", 0) if setting == "strict_optional" else ("false", 1)
    return None


_MYPY_STRICT = (
    "warn_unused_configs", "disallow_any_generics", "disallow_subclassing_any",
    "disallow_untyped_calls", "disallow_untyped_defs", "disallow_incomplete_defs",
    "check_untyped_defs", "disallow_untyped_decorators", "warn_redundant_casts",
    "warn_unused_ignores", "warn_return_any", "no_implicit_reexport", "strict_equality",
    "extra_checks",
)  # fmt: skip
_MYPY_CHECKS = (*_MYPY_STRICT, "strict_optional", "disallow_any_unimported",
                "disallow_any_expr", "disallow_any_decorated", "disallow_any_explicit",
                "warn_unreachable", "no_implicit_optional")  # fmt: skip
_TS_STRICT = (
    "noImplicitAny", "strictNullChecks", "strictFunctionTypes", "strictBindCallApply",
    "strictPropertyInitialization", "noImplicitThis", "useUnknownInCatchVariables",
    "alwaysStrict", "strictBuiltinIteratorReturn",
)  # fmt: skip
_TS_CHECKS = (
    "noImplicitReturns", "noUncheckedIndexedAccess", "noFallthroughCasesInSwitch",
    "exactOptionalPropertyTypes", "noImplicitOverride", "noUnusedLocals",
    "noUnusedParameters", "noPropertyAccessFromIndexSignature", "checkJs",
)  # fmt: skip
_TS_LOOSE_WHEN_TRUE = (
    "allowUnreachableCode", "allowUnusedLabels", "suppressExcessPropertyErrors",
    "suppressImplicitAnyIndexErrors",
)  # fmt: skip


class Loosening(BaseModel):
    """One setting a PR loosens, with every rule it switches off there."""

    path: str  # the config file
    tool: str
    category: Category
    kind: Kind
    setting: str  # the key, as the tool names it
    scope: str  # "everywhere", a path pattern, a mypy module pattern or a tsconfig project
    rules: list[str] = Field(default_factory=list)
    before: str | None = None  # for level, threshold and option changes
    after: str | None = None
    reaches: Reach


class NotRead(BaseModel):
    path: str
    reason: str


class Report(BaseModel):
    """Settings a PR loosens in tool configs. Evidence only: never scored or gated."""

    base: str
    head: str
    configs: list[str] = Field(default_factory=list)  # changed config files that were read
    loosened: list[Loosening] = Field(default_factory=list)
    tightened: int = 0  # entries the PR restores or makes stricter
    moved: int = 0  # entries that only moved to another config file
    not_read: list[NotRead] = Field(default_factory=list)


# ── internal records ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Entry:
    """A rule, linter or path the config switches off (``on=False``) or on (``on=True``).

    Adding an off entry loosens; removing an on entry loosens.
    """

    tool: str
    category: Category
    kind: Kind
    setting: str
    scope: str
    rule: str
    on: bool = False

    def key(self) -> tuple[str, str, str, str, str, bool]:
        return (self.tool, self.kind, self.setting, self.scope, self.rule, self.on)


@dataclass(frozen=True)
class _Value:
    """A setting with a value; ``rank`` orders values, higher is looser."""

    tool: str
    category: Category
    kind: Kind
    setting: str
    scope: str
    shown: str
    rank: float

    def key(self) -> tuple[str, str, str]:
        return (self.tool, self.setting, self.scope)


@dataclass
class _Parsed:
    entries: list[_Entry]
    values: list[_Value]


class _Unreadable(ValueError):
    pass


# ── small helpers ────────────────────────────────────────────────────────────────────


def _list(value: Any) -> list[str]:
    """Codes from a TOML/JSON/YAML list or an INI/clang-tidy comma/newline string."""
    if value is None or isinstance(value, bool):
        return []
    if isinstance(value, list | tuple):
        return [str(v).strip() for v in value if str(v).strip()]
    out = []
    for line in str(value).splitlines():
        line = re.sub(r"(^|\s)#.*$", "", line)
        out += [part.strip() for part in re.split(r"[,\s]+", line) if part.strip()]
    return out


def _table(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "yes", "on", "1"):
        return True
    if isinstance(value, str) and value.strip().lower() in ("false", "no", "off", "0"):
        return False
    return None


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(str(value).strip())
    except ValueError:
        return None


def _shown(value: float) -> str:
    return str(int(value)) if value == int(value) else str(value)


def _scope(directory: str, pattern: str | None = None) -> str:
    """A path scope relative to the repo, given one relative to the config's directory."""
    if not directory:
        return pattern or "everywhere"
    return f"{directory}/{pattern}" if pattern else f"{directory}/**"


def _security(tool: str, rule: str) -> bool:
    r = rule.lower()
    if tool == "bandit" or "gosec" in r or re.search(r"(^|[^a-z0-9])g\d{3}\b", r):
        return True
    if tool in ("ruff", "flake8"):
        return r == "all" or bool(re.fullmatch(r"s\d*", r))
    if tool == "clang-tidy":
        return r in ("*", "-*") or r.lstrip("-").startswith(("cert-", "clang-analyzer-security"))
    if tool in ("rustc", "clippy"):
        return "unsafe" in r
    if tool == "eslint":
        return r.startswith(("security/", "no-unsanitized/")) or r in (
            "no-eval", "no-implied-eval", "no-new-func", "no-script-url")  # fmt: skip
    if tool == "pylint":
        return r in ("eval-used", "exec-used", "w0123", "w0122")
    return False


def _category(tool: str, rule: str, default: Category) -> Category:
    return "security" if _security(tool, rule) else default


def _off(tool: str, default: Category, kind: Kind, setting: str, scope: str,
         rules: Iterable[str]) -> list[_Entry]:  # fmt: skip
    return [_Entry(tool, _category(tool, r, default), kind, setting, scope, r) for r in rules]


def _on(tool: str, default: Category, kind: Kind, setting: str, scope: str,
        rules: Iterable[str]) -> list[_Entry]:  # fmt: skip
    return [_Entry(tool, _category(tool, r, default), kind, setting, scope, r, on=True)
            for r in rules]  # fmt: skip


def _jsonc(text: str) -> Any:
    """JSON with comments and trailing commas (tsconfig, .eslintrc), read as data."""
    out: list[str] = []
    i, n, in_str = 0, len(text), False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            out.append(c)
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        else:
            out.append(c)
        i += 1
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", "".join(out)))


class _CaseKeepingParser(configparser.ConfigParser):
    def optionxform(self, optionstr: str) -> str:
        return optionstr


def _ini(text: str) -> configparser.ConfigParser:
    parser = _CaseKeepingParser(interpolation=None, strict=False)
    parser.read_string(text)
    return parser


# ── Python tools ─────────────────────────────────────────────────────────────────────


def _ruff(table: dict[str, Any], d: str, setting_prefix: str) -> _Parsed:
    entries: list[_Entry] = []
    values: list[_Value] = []
    lint = _table(table.get("lint"))
    for src, prefix in ((table, setting_prefix), (lint, f"{setting_prefix}lint.")):
        for key in ("ignore", "extend-ignore"):
            entries += _off("ruff", "lint", "ignore", f"{prefix}{key}", _scope(d),
                            _list(src.get(key)))  # fmt: skip
        for key in ("select", "extend-select"):
            entries += _on("ruff", "lint", "deselect", f"{prefix}{key}", _scope(d),
                           _list(src.get(key)))  # fmt: skip
        for key in ("per-file-ignores", "extend-per-file-ignores"):
            for pattern, codes in _table(src.get(key)).items():
                entries += _off("ruff", "lint", "per-file-ignore", f"{prefix}{key}",
                                _scope(d, pattern), _list(codes))  # fmt: skip
        mccabe = _number(_table(src.get("mccabe")).get("max-complexity"))
        if mccabe is not None:
            values.append(_Value("ruff", "lint", "threshold", "mccabe.max-complexity",
                                 _scope(d), _shown(mccabe), mccabe))  # fmt: skip
    for key in ("exclude", "extend-exclude"):
        entries += _off("ruff", "lint", "exclude", f"{setting_prefix}{key}", _scope(d),
                        _list(table.get(key)))  # fmt: skip
    length = _number(table.get("line-length"))
    if length is not None:
        values.append(_Value("ruff", "lint", "threshold", "line-length", _scope(d),
                             _shown(length), length))  # fmt: skip
    return _Parsed(entries, values)


def _flake8(section: configparser.SectionProxy, d: str) -> _Parsed:
    entries: list[_Entry] = []
    values: list[_Value] = []
    for key in ("ignore", "extend-ignore", "extend_ignore"):
        entries += _off("flake8", "lint", "ignore", key, _scope(d), _list(section.get(key)))
    for key in ("select", "extend-select", "extend_select"):
        entries += _on("flake8", "lint", "deselect", key, _scope(d), _list(section.get(key)))
    for key in ("per-file-ignores", "per_file_ignores"):
        raw = section.get(key) or ""
        for match in re.finditer(r"(\S+?)\s*:\s*([A-Z0-9, \t]+)", raw):
            entries += _off("flake8", "lint", "per-file-ignore", key,
                            _scope(d, match[1]), _list(match[2]))  # fmt: skip
    for key in ("exclude", "extend-exclude", "extend_exclude"):
        entries += _off("flake8", "lint", "exclude", key, _scope(d), _list(section.get(key)))
    for key in ("max-line-length", "max_line_length", "max-complexity", "max_complexity"):
        number = _number(section.get(key))
        if number is not None:
            name = key.replace("_", "-")
            values.append(_Value("flake8", "lint", "threshold", name, _scope(d),
                                 _shown(number), number))  # fmt: skip
    return _Parsed(entries, values)


def _pylint(disable: Any, enable: Any, d: str, setting: str) -> _Parsed:
    return _Parsed(
        _off("pylint", "lint", "ignore", f"{setting}disable", _scope(d), _list(disable))
        + _on("pylint", "lint", "deselect", f"{setting}enable", _scope(d), _list(enable)),
        [],
    )


def _mypy_section(get: Any, scope: str, is_global: bool) -> _Parsed:
    """One mypy section: ``get(key)`` returns the raw value or None."""
    kind: Kind = "ignore" if is_global else "per-file-ignore"
    flags = [f for f in ("ignore_errors", "ignore_missing_imports") if _bool(get(f))]
    entries = [_Entry("mypy", "type", kind, f, scope, f"{f}=true") for f in flags]
    entries += _off("mypy", "type", kind, "disable_error_code", scope,
                    _list(get("disable_error_code")))  # fmt: skip
    entries += _on("mypy", "type", "deselect", "enable_error_code", scope,
                   _list(get("enable_error_code")))  # fmt: skip
    extra = _mypy_global(get, scope) if is_global else _mypy_module(get, scope)
    return _Parsed(entries + extra.entries, extra.values)


def _mypy_global(get: Any, scope: str) -> _Parsed:
    """The global section's effective check flags, with ``strict`` switching its set on."""
    strict = bool(_bool(get("strict")))
    values = [_Value("mypy", "type", "level", "strict", scope, "true" if strict else "false",
                     0 if strict else 1)]  # fmt: skip
    for flag in _MYPY_CHECKS:
        explicit = _bool(get(flag))
        default = flag == "strict_optional" or (strict and flag in _MYPY_STRICT)
        on = default if explicit is None else explicit
        values.append(_Value("mypy", "type", "level", flag, scope,
                             "true" if on else "false", 0 if on else 1))  # fmt: skip
    follow = get("follow_imports")
    if follow:
        rank = {"silent": 1, "skip": 2}.get(str(follow), 0)
        values.append(_Value("mypy", "type", "level", "follow_imports", scope, str(follow),
                             rank))  # fmt: skip
    raw = get("exclude")
    excluded = raw if isinstance(raw, list) else str(raw or "").splitlines()
    entries = _off("mypy", "type", "exclude", "exclude", scope,
                   [str(x).strip() for x in excluded if str(x).strip()])  # fmt: skip
    return _Parsed(entries, values)


def _mypy_module(get: Any, scope: str) -> _Parsed:
    """A per-module section: check flags set false and imports silenced there."""
    entries = [_Entry("mypy", "type", "level", flag, scope, f"{flag}=false")
               for flag in _MYPY_CHECKS if _bool(get(flag)) is False]  # fmt: skip
    follow = get("follow_imports")
    if str(follow) in ("silent", "skip"):
        entries.append(_Entry("mypy", "type", "level", "follow_imports", scope,
                              f"follow_imports={follow}"))  # fmt: skip
    return _Parsed(entries, [])


def _mypy_scope(d: str, modules: str | None) -> str:
    if modules is None:
        return _scope(d)
    return "module " + ", ".join(m.strip() for m in modules.split(",") if m.strip())


def _coverage(run: Any, report: Any, d: str, prefix: str) -> _Parsed:
    def get(table: Any, key: str) -> Any:
        if isinstance(table, configparser.SectionProxy):
            return table.get(key)
        return _table(table).get(key)

    entries: list[_Entry] = []
    values: list[_Value] = []
    entries += _off("coverage", "coverage", "exclude", f"{prefix}run.omit", _scope(d),
                    _list(get(run, "omit")))  # fmt: skip
    entries += _off("coverage", "coverage", "exclude", f"{prefix}report.omit", _scope(d),
                    _list(get(report, "omit")))  # fmt: skip
    for key in ("exclude_lines", "exclude_also"):
        raw = get(report, key)
        lines = raw if isinstance(raw, list) else str(raw or "").splitlines()
        entries += _off("coverage", "coverage", "ignore", f"{prefix}report.{key}", _scope(d),
                        [str(x).strip() for x in lines if str(x).strip()])  # fmt: skip
    under = _number(get(report, "fail_under"))
    if under is not None:
        values.append(_Value("coverage", "coverage", "threshold", "fail_under", _scope(d),
                             _shown(under), -under))  # fmt: skip
    return _Parsed(entries, values)


def _pyright(table: dict[str, Any], d: str) -> _Parsed:
    entries: list[_Entry] = []
    values: list[_Value] = []
    modes = {"strict": 0, "standard": 1, "basic": 2, "off": 3}
    mode = table.get("typeCheckingMode")
    if isinstance(mode, str) and mode in modes:
        values.append(_Value("pyright", "type", "level", "typeCheckingMode", _scope(d),
                             mode, modes[mode]))  # fmt: skip
    levels = {"error": 0, "warning": 1, "information": 2}
    for key, value in table.items():
        if not key.startswith("report"):
            continue
        if value is False or value == "none":
            entries.append(_Entry("pyright", "type", "ignore", key, _scope(d), key))
        elif isinstance(value, str) and value in levels:
            values.append(_Value("pyright", "type", "level", key, _scope(d), value,
                                 levels[value]))  # fmt: skip
    for key in ("ignore", "exclude"):
        entries += _off("pyright", "type", "exclude", key, _scope(d), _list(table.get(key)))
    entries += _on("pyright", "type", "deselect", "strict", _scope(d),
                   _list(table.get("strict")))  # fmt: skip
    return _Parsed(entries, values)


def _pyproject(data: dict[str, Any], d: str) -> _Parsed:
    tool = _table(data.get("tool"))
    parts: list[_Parsed] = []
    if "ruff" in tool:
        parts.append(_ruff(_table(tool["ruff"]), d, ""))
    mypy = _table(tool.get("mypy"))
    if mypy:
        parts.append(_mypy_section(mypy.get, _scope(d), True))
        for override in mypy.get("overrides") or []:
            override = _table(override)
            modules = override.get("module")
            names = ", ".join(_list(modules)) if modules else "?"
            parts.append(_mypy_section(override.get, _mypy_scope(d, names), False))
    pylint = _table(tool.get("pylint"))
    for name in ("messages_control", "messages control", "MESSAGES CONTROL"):
        section = _table(pylint.get(name))
        if section:
            parts.append(_pylint(section.get("disable"), section.get("enable"), d, ""))
    bandit = _table(tool.get("bandit"))
    if bandit:
        parts.append(_Parsed(
            _off("bandit", "security", "ignore", "tool.bandit.skips", _scope(d),
                 _list(bandit.get("skips")))
            + _off("bandit", "security", "exclude", "tool.bandit.exclude_dirs", _scope(d),
                   _list(bandit.get("exclude_dirs"))),
            [],
        ))  # fmt: skip
    coverage = _table(tool.get("coverage"))
    if coverage:
        parts.append(_coverage(coverage.get("run"), coverage.get("report"), d, ""))
    if "pyright" in tool:
        parts.append(_pyright(_table(tool["pyright"]), d))
    return _merge(parts)


def _ini_file(name: str, text: str, d: str) -> _Parsed:
    cfg = _ini(text)
    parts: list[_Parsed] = []
    for section in cfg.sections():
        lower = section.lower()
        body = cfg[section]
        if lower == "flake8" and name in ("setup.cfg", "tox.ini", ".flake8"):
            parts.append(_flake8(body, d))
        elif lower == "mypy" and name in ("setup.cfg", "mypy.ini", ".mypy.ini"):
            parts.append(_mypy_section(body.get, _scope(d), True))
        elif lower.startswith("mypy-") and name in ("setup.cfg", "mypy.ini", ".mypy.ini"):
            parts.append(_mypy_section(body.get, _mypy_scope(d, section[5:]), False))
        elif lower.replace("_", " ").endswith("messages control"):
            parts.append(_pylint(body.get("disable"), body.get("enable"), d, ""))
    prefix = "" if name == ".coveragerc" else "coverage:"
    if name in (".coveragerc", "setup.cfg", "tox.ini"):
        run = cfg[f"{prefix}run"] if cfg.has_section(f"{prefix}run") else None
        report = cfg[f"{prefix}report"] if cfg.has_section(f"{prefix}report") else None
        if run is not None or report is not None:
            parts.append(_coverage(run, report, d, ""))
    return _merge(parts)


# ── JavaScript and TypeScript ────────────────────────────────────────────────────────


def _eslint_level(value: Any) -> str | None:
    level = value[0] if isinstance(value, list) and value else value
    if isinstance(level, int) and not isinstance(level, bool):
        return {0: "off", 1: "warn", 2: "error"}.get(level)
    return level if isinstance(level, str) else None


def _eslint(config: dict[str, Any], d: str) -> _Parsed:
    entries: list[_Entry] = []
    values: list[_Value] = []
    ranks = {"error": 0, "warn": 1}

    def rules(table: Any, scope: str, setting: str) -> None:
        for rule, value in _table(table).items():
            level = _eslint_level(value)
            if level == "off":
                kind: Kind = "ignore" if scope == _scope(d) else "per-file-ignore"
                entries.extend(_off("eslint", "lint", kind, setting, scope, [rule]))
            elif level in ranks:
                category = _category("eslint", rule, "lint")
                values.append(_Value("eslint", category, "level", f"{setting}.{rule}", scope,
                                     str(level), ranks[level]))  # fmt: skip

    rules(config.get("rules"), _scope(d), "rules")
    for i, override in enumerate(config.get("overrides") or []):
        override = _table(override)
        files = ", ".join(_scope(d, f) for f in _list(override.get("files"))) or f"override {i}"
        rules(override.get("rules"), files, "overrides.rules")
    entries += _off("eslint", "lint", "exclude", "ignorePatterns", _scope(d),
                    _list(config.get("ignorePatterns")))  # fmt: skip
    entries += _on("eslint", "lint", "deselect", "extends", _scope(d),
                   _list(config.get("extends")))  # fmt: skip
    return _Parsed(entries, values)


def _tsconfig(config: dict[str, Any], path: str) -> _Parsed:
    options = _table(config.get("compilerOptions"))
    inherits = "extends" in config
    entries = _off("tsc", "type", "exclude", "exclude", path, _list(config.get("exclude")))
    values: list[_Value] = []
    strict = _bool(options.get("strict"))
    if strict is not None or not inherits:
        values.append(_Value("tsc", "type", "level", "strict", path,
                             "true" if strict else "false", 0 if strict else 1))  # fmt: skip
    else:
        values.append(_Value("tsc", "type", "level", "strict", path, "(inherited)", _INHERITED))
    for flag in (*_TS_STRICT, *_TS_CHECKS):
        explicit = _bool(options.get(flag))
        if explicit is None and flag in _TS_STRICT and strict is not None:
            explicit = strict
        if explicit is None and inherits:  # from the config it extends, not followed
            values.append(_Value("tsc", "type", "level", flag, path, "(inherited)", _INHERITED))
            continue
        on = bool(explicit)
        values.append(_Value("tsc", "type", "level", flag, path,
                             "true" if on else "false", 0 if on else 1))  # fmt: skip
    for flag in _TS_LOOSE_WHEN_TRUE:
        if _bool(options.get(flag)):
            entries.append(_Entry("tsc", "type", "level", flag, path, f"{flag}=true"))
    return _Parsed(entries, values)


# ── C, C++, Go and Rust ──────────────────────────────────────────────────────────────


def _clang_tidy(config: dict[str, Any], d: str) -> _Parsed:
    entries: list[_Entry] = []
    for check in _list(config.get("Checks")):
        if check.startswith("-"):
            entries += _off("clang-tidy", "lint", "ignore", "Checks", _scope(d), [check[1:]])
        else:
            entries += _on("clang-tidy", "lint", "deselect", "Checks", _scope(d), [check])
    errors = [c for c in _list(config.get("WarningsAsErrors")) if not c.startswith("-")]
    entries += _on("clang-tidy", "lint", "level", "WarningsAsErrors", _scope(d), errors)
    values: list[_Value] = []
    options = config.get("CheckOptions")
    pairs: Iterable[tuple[Any, Any]]
    if isinstance(options, list):
        pairs = ((_table(o).get("key"), _table(o).get("value")) for o in options)
    else:
        pairs = _table(options).items()
    for key, value in pairs:
        if key is not None:
            values.append(_Value("clang-tidy", "lint", "option", f"CheckOptions.{key}",
                                 _scope(d), str(value), 0))  # fmt: skip
    return _Parsed(entries, values)


def _golangci(config: dict[str, Any], d: str) -> _Parsed:
    entries: list[_Entry] = []
    values: list[_Value] = []
    linters = _table(config.get("linters"))
    issues = _table(config.get("issues"))
    run = _table(config.get("run"))
    exclusions = _table(linters.get("exclusions"))
    tool = "golangci-lint"
    entries += _off(tool, "lint", "ignore", "linters.disable", _scope(d),
                    _list(linters.get("disable")))  # fmt: skip
    entries += _on(tool, "lint", "deselect", "linters.enable", _scope(d),
                   _list(linters.get("enable")))  # fmt: skip
    if _bool(linters.get("disable-all")):
        entries.append(_Entry(tool, "lint", "ignore", "linters.disable-all", _scope(d),
                              "disable-all"))  # fmt: skip
    if _bool(linters.get("enable-all")):
        entries.append(_Entry(tool, "lint", "deselect", "linters.enable-all", _scope(d),
                              "enable-all", on=True))  # fmt: skip
    default = linters.get("default")
    defaults = {"all": 0, "standard": 1, "fast": 2, "none": 3}
    if isinstance(default, str) and default in defaults:
        values.append(_Value(tool, "lint", "level", "linters.default", _scope(d), default,
                             defaults[default]))  # fmt: skip
    v1_settings = _table(config.get("linters-settings"))
    v2_settings = _table(linters.get("settings"))
    for settings_key, settings in (("linters-settings", v1_settings),
                                   ("linters.settings", v2_settings)):  # fmt: skip
        gosec = [f"gosec:{r}" for r in _list(_table(settings.get("gosec")).get("excludes"))]
        entries += _off(tool, "security", "ignore", f"{settings_key}.gosec.excludes",
                        _scope(d), gosec)  # fmt: skip
        govet = _table(settings.get("govet"))
        entries += _off(tool, "lint", "ignore", f"{settings_key}.govet.disable", _scope(d),
                        [f"govet:{r}" for r in _list(govet.get("disable"))])  # fmt: skip
    for setting, rules in (("issues.exclude-rules", issues.get("exclude-rules")),
                           ("linters.exclusions.rules", exclusions.get("rules"))):  # fmt: skip
        for rule in rules or []:
            rule = _table(rule)
            names = ",".join(_list(rule.get("linters"))) or "all linters"
            text = rule.get("text") or rule.get("source")
            label = f"{names} text~{text}" if text else names
            path = rule.get("path")
            kind: Kind = "per-file-ignore" if path else "ignore"
            scope = _scope(d, str(path)) if path else _scope(d)
            if rule.get("path-except"):
                scope = f"{scope} except {rule['path-except']}"
            entries += _off(tool, "lint", kind, setting, scope, [label])
    entries += _off(tool, "lint", "ignore", "issues.exclude", _scope(d),
                    [f"text~{t}" for t in _list(issues.get("exclude"))])  # fmt: skip
    entries += _off(tool, "lint", "deselect", "linters.exclusions.presets", _scope(d),
                    [f"preset:{p}" for p in _list(exclusions.get("presets"))])  # fmt: skip
    for setting, paths in (("issues.exclude-dirs", issues.get("exclude-dirs")),
                           ("issues.exclude-files", issues.get("exclude-files")),
                           ("run.skip-dirs", run.get("skip-dirs")),
                           ("run.skip-files", run.get("skip-files")),
                           ("linters.exclusions.paths", exclusions.get("paths"))):  # fmt: skip
        entries += _off(tool, "lint", "exclude", setting, _scope(d), _list(paths))
    return _Parsed(entries, values)


def _cargo(data: dict[str, Any], d: str) -> _Parsed:
    entries: list[_Entry] = []
    values: list[_Value] = []
    ranks = {"forbid": 0, "deny": 1, "warn": 2}
    workspace = _table(data.get("workspace")).get("lints")
    for prefix, lints in (("lints", data.get("lints")), ("workspace.lints", workspace)):
        for group, table in _table(lints).items():
            for name, value in _table(table).items():
                level = _table(value).get("level") if isinstance(value, dict) else value
                rule = name if group == "rust" else f"{group}::{name}"
                tool = "clippy" if group == "clippy" else "rustc"
                setting = f"{prefix}.{group}"
                if level == "allow":
                    entries += _off(tool, "lint", "ignore", setting, _scope(d), [rule])
                elif isinstance(level, str) and level in ranks:
                    category = _category(tool, rule, "lint")
                    values.append(_Value(tool, category, "level", f"{setting}.{name}",
                                         _scope(d), level, ranks[level]))  # fmt: skip
    return _Parsed(entries, values)


def _clippy_toml(data: dict[str, Any], d: str) -> _Parsed:
    entries: list[_Entry] = []
    values: list[_Value] = []
    for key, value in data.items():
        if key.startswith("disallowed-") and isinstance(value, list):
            names = [str(_table(v).get("path", "")) if isinstance(v, dict) else str(v)
                     for v in value]  # fmt: skip
            entries += _on("clippy", "lint", "deselect", key, _scope(d), [n for n in names if n])
        elif key.startswith(("allow-", "accept-")) and _bool(value):
            entries.append(_Entry("clippy", "lint", "level", key, _scope(d), f"{key}=true"))
        elif (number := _number(value)) is not None:
            limit = key.endswith(("-threshold", "-limit")) or key.startswith(("max-", "too-"))
            values.append(_Value("clippy", "lint", "threshold" if limit else "option", key,
                                 _scope(d), _shown(number), number if limit else 0))  # fmt: skip
    return _Parsed(entries, values)


# ── dispatch ─────────────────────────────────────────────────────────────────────────

_READS_IN_COMPLIANCE = {
    # tool -> settings Forge's own Compliance run reads from the repo's file
    "tsc": None,  # every setting of tsconfig.json (only that file name: see _reaches)
    "clippy": None,
    "rustc": None,
    "clang-tidy": ("CheckOptions.",),
}


def _reaches(tool: str, setting: str, category: Category, path: str) -> Reach:
    if tool in _READS_IN_COMPLIANCE:
        prefixes = _READS_IN_COMPLIANCE[tool]
        own = tool != "tsc" or PurePosixPath(path).name == "tsconfig.json"
        if own and (prefixes is None or setting.startswith(prefixes)):
            return "compliance"
    return "security-sarif" if category == "security" else "repo-ci"


def is_config(path: str) -> bool:
    """Whether ``path`` is a config file this module reads or lists."""
    name = PurePosixPath(path).name
    return (
        name in RUFF_FILES | INI_FILES | ESLINT_DATA | ESLINT_JS | GOLANGCI | CLIPPY
        or name in ("pyproject.toml", "pyrightconfig.json", "package.json", ".clang-tidy",
                    "Cargo.toml")
        or bool(_TSCONFIG.match(name))
    )  # fmt: skip


def _eslintrc(text: str, d: str, yaml_only: bool) -> _Parsed:
    if not yaml_only:
        try:
            return _eslint(_table(_jsonc(text)), d)
        except json.JSONDecodeError:
            pass  # .eslintrc may be YAML
    return _eslint(_table(yaml.safe_load(text)), d)


def _golangci_file(name: str, text: str, d: str) -> _Parsed:
    if name.endswith(".toml"):
        return _golangci(tomllib.loads(text), d)
    if name.endswith(".json"):
        return _golangci(_table(json.loads(text)), d)
    return _golangci(_table(yaml.safe_load(text)), d)


def _dispatch(path: str, name: str, d: str, text: str) -> _Parsed:
    if name in INI_FILES:
        return _ini_file(name, text, d)
    if name in ESLINT_DATA:
        return _eslintrc(text, d, yaml_only=name.endswith((".yaml", ".yml")))
    if name in GOLANGCI:
        return _golangci_file(name, text, d)
    if _TSCONFIG.match(name):
        return _tsconfig(_table(_jsonc(text)), path)
    readers: dict[str, Callable[[], _Parsed]] = {
        "pyproject.toml": lambda: _pyproject(tomllib.loads(text), d),
        "ruff.toml": lambda: _ruff(tomllib.loads(text), d, ""),
        ".ruff.toml": lambda: _ruff(tomllib.loads(text), d, ""),
        "pyrightconfig.json": lambda: _pyright(_table(_jsonc(text)), d),
        "package.json": lambda: _eslint(_table(_table(json.loads(text)).get("eslintConfig")), d),
        ".clang-tidy": lambda: _clang_tidy(_table(yaml.safe_load(text)), d),
        "Cargo.toml": lambda: _cargo(tomllib.loads(text), d),
        "clippy.toml": lambda: _clippy_toml(tomllib.loads(text), d),
        ".clippy.toml": lambda: _clippy_toml(tomllib.loads(text), d),
    }
    reader = readers.get(name)
    return reader() if reader is not None else _Parsed([], [])


def parse(path: str, text: str) -> _Parsed:
    """Every off/on entry and value one config file sets. Raises _Unreadable."""
    pure = PurePosixPath(path)
    d = "" if str(pure.parent) == "." else str(pure.parent)
    try:
        return _dispatch(path, pure.name, d, text)
    except (ValueError, yaml.YAMLError, configparser.Error, TypeError, AttributeError) as exc:
        raise _Unreadable(f"{type(exc).__name__}: {str(exc).splitlines()[0][:120]}") from exc


def _merge(parts: Iterable[_Parsed]) -> _Parsed:
    entries: list[_Entry] = []
    values: list[_Value] = []
    for part in parts:
        entries += part.entries
        values += part.values
    return _Parsed(entries, values)


# ── reading revisions and comparing ──────────────────────────────────────────────────


def _read(repo: Path, rev: str, path: str) -> str | None:
    if not gitutil.exists_at(repo, rev, path):
        return None
    size = int(gitutil.run_git(repo, "cat-file", "-s", f"{rev}:{path}").strip() or 0)
    if size > MAX_BYTES:
        raise _Unreadable(f"over {MAX_BYTES // 1_000_000} MB")
    return gitutil.run_git(repo, "show", f"{rev}:{path}")


def _side(by_path: dict[str, _Parsed]) -> Iterator[tuple[str, _Entry]]:
    for path in sorted(by_path):
        for entry in by_path[path].entries:
            yield path, entry


def _values(by_path: dict[str, _Parsed]) -> dict[tuple[str, str, str], tuple[str, _Value]]:
    """The loosest value per (tool, setting, scope) over the files, with its file."""
    out: dict[tuple[str, str, str], tuple[str, _Value]] = {}
    for path in sorted(by_path):
        for value in by_path[path].values:
            if value.key() not in out or value.rank > out[value.key()][1].rank:
                out[value.key()] = (path, value)
    return out


def _compare_entries(base: dict[str, _Parsed], head: dict[str, _Parsed], report: Report) -> None:
    """Off entries added and on entries removed, grouped by file and setting."""
    base_keys = {e.key(): p for p, e in _side(base)}
    head_keys = {e.key(): p for p, e in _side(head)}
    groups: dict[tuple[str, str, Category, Kind, str, str], set[str]] = {}
    for side, other, in_head in ((head, base_keys, True), (base, head_keys, False)):
        for path, entry in dict.fromkeys(_side(side)):
            if entry.key() in other:
                if in_head and other[entry.key()] != path:
                    report.moved += 1
                continue
            if in_head == entry.on:  # an on entry added, or an off entry removed
                report.tightened += 1
                continue
            kind: Kind = "deselect" if entry.on and entry.kind != "level" else entry.kind
            group = (path, entry.tool, entry.category, kind, entry.setting, entry.scope)
            groups.setdefault(group, set()).add(entry.rule)
    for (path, tool, category, kind, setting, scope), rules in groups.items():
        report.loosened.append(Loosening(
            path=path, tool=tool, category=category, kind=kind, setting=setting, scope=scope,
            rules=sorted(rules), reaches=_reaches(tool, setting, category, path),
        ))  # fmt: skip


def _change(
    key: tuple[str, str, str], old: _Value | None, new: _Value | None
) -> tuple[str, str, int] | None:
    """(before, after, direction) of one value: 1 looser, -1 tighter; None if not compared."""
    sample = new or old
    if sample is None:
        return None
    if sample.kind == "option":
        before, after = (old.shown if old else "(unset)"), (new.shown if new else "(unset)")
        return (before, after, 1) if before != after else None
    default = _default(key[0], key[1])
    old_value = (old.shown, old.rank) if old else default
    new_value = (new.shown, new.rank) if new else default
    if old_value is None or new_value is None:
        return None  # missing at one revision, and the tool's default is unknown
    if math.isnan(old_value[1]) or math.isnan(new_value[1]) or old_value[1] == new_value[1]:
        return None  # inherited at one revision (the extended config isn't read), or equal
    return old_value[0], new_value[0], 1 if new_value[1] > old_value[1] else -1


def _compare_values(base: dict[str, _Parsed], head: dict[str, _Parsed], report: Report) -> None:
    before, after = _values(base), _values(head)
    for key in sorted(set(before) | set(after)):
        old, new = before.get(key), after.get(key)
        change = _change(key, old[1] if old else None, new[1] if new else None)
        if change is None:
            continue
        if change[2] < 0:
            report.tightened += 1
            continue
        pair = new or old
        if pair is None:
            continue
        path, sample = pair
        report.loosened.append(Loosening(
            path=path, tool=sample.tool, category=sample.category, kind=sample.kind,
            setting=sample.setting, scope=sample.scope, before=change[0], after=change[1],
            reaches=_reaches(sample.tool, sample.setting, sample.category, path),
        ))  # fmt: skip


def compare(base: dict[str, _Parsed], head: dict[str, _Parsed], report: Report) -> None:
    """Fill ``report`` with what ``head`` loosens relative to ``base`` (path -> parsed)."""
    _compare_entries(base, head, report)
    _compare_values(base, head, report)
    report.loosened.sort(key=lambda x: (x.path, x.tool, x.setting, x.scope, x.kind))


def collect(repo: Path, base: str, head: str = "HEAD", *, merge_base: bool = True) -> Report:
    """Settings the PR loosens in the tool configs it changes. Reads git only."""
    head_sha = gitutil.resolve(repo, head)
    base_sha = gitutil.resolve(repo, base)
    if merge_base:
        base_sha = gitutil.merge_base(repo, base_sha, head_sha)
    report = Report(base=base_sha, head=head_sha)
    paths = sorted(
        p for p in {*gitutil.changed_files(repo, base_sha, head_sha),
                    *gitutil.deleted_files(repo, base_sha, head_sha)}
        if is_config(p)
    )  # fmt: skip
    before: dict[str, _Parsed] = {}
    after: dict[str, _Parsed] = {}
    for path in paths:
        if PurePosixPath(path).name in ESLINT_JS:
            report.not_read.append(NotRead(path=path, reason="JavaScript config: reading it "
                                           "would run it; review it by hand"))  # fmt: skip
            continue
        try:
            sides = [(rev, _read(repo, rev, path)) for rev in (base_sha, head_sha)]
            parsed = [(rev, parse(path, text)) for rev, text in sides if text is not None]
        except _Unreadable as exc:
            report.not_read.append(NotRead(path=path, reason=str(exc)))
            continue
        report.configs.append(path)
        for rev, result in parsed:
            (before if rev == base_sha else after)[path] = result
    compare(before, after, report)
    return report


_KIND_LABEL: dict[str, str] = {
    "ignore": "rules switched off",
    "per-file-ignore": "rules off for a path",
    "deselect": "no longer selected",
    "exclude": "paths no longer checked",
    "level": "relaxed",
    "threshold": "limit loosened",
    "option": "option changed",
}
_REACH_LABEL: dict[str, str] = {
    "compliance": "**Forge's Compliance run**",
    "security-sarif": "repo scanner (its SARIF may feed Security)",
    "repo-ci": "repo's own CI",
}
MAX_ROWS = 40


def summary(report: Report) -> str:
    files = len({x.path for x in report.loosened})
    reach = sum(1 for x in report.loosened if x.reaches == "compliance")
    security = sum(1 for x in report.loosened if x.category == "security")
    parts = [f"{len(report.loosened)} loosened in {files} config file{'s' * (files != 1)}"]
    if reach:
        parts.append(f"{reach} reach Forge's Compliance run")
    if security:
        parts.append(f"{security} security")
    if report.tightened:
        parts.append(f"{report.tightened} tightened")
    if report.moved:
        parts.append(f"{report.moved} moved")
    if report.not_read:
        parts.append(f"{len(report.not_read)} not read")
    return ", ".join(parts)


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _what(item: Loosening) -> str:
    if item.before is not None or item.after is not None:
        before, after = _cell(item.before or ""), _cell(item.after or "")
        return f"`{_cell(item.setting)}`: `{before}` → `{after}`"
    rules = ", ".join(f"`{_cell(r)}`" for r in item.rules[:8])
    more = f" and {len(item.rules) - 8} more" if len(item.rules) > 8 else ""
    return f"`{_cell(item.setting)}`: {rules}{more}"


def markdown(report: Report) -> str:
    """The scorecard section; empty when the PR loosens nothing and every config was read."""
    if not report.loosened and not report.not_read:
        return ""
    lines = ["", "### Suppressions set in tool configs (informational)", ""]
    if report.loosened:
        lines += [
            f"This PR loosens settings in the configs it changes: {summary(report)}. "
            "Not scored or gated; check each one is meant and says why.",
            "",
            "| Config | Tool | Change | Scope | Setting and rules | Reaches |",
            "|---|---|---|---|---|---|",
        ]
        for item in report.loosened[:MAX_ROWS]:
            flag = " (security)" if item.category == "security" else ""
            lines.append(
                f"| `{_cell(item.path)}` | {item.tool} | {_KIND_LABEL[item.kind]}{flag} | "
                f"{_cell(item.scope)} | {_what(item)} | {_REACH_LABEL[item.reaches]} |"
            )
        if len(report.loosened) > MAX_ROWS:
            lines.append(f"\n{len(report.loosened) - MAX_ROWS} more: "
                         "`forge config-suppressions --json` lists every one.")  # fmt: skip
    for unread in report.not_read:
        lines.append(f"\nChanged but not read: `{_cell(unread.path)}` ({_cell(unread.reason)}).")
    return "\n".join(lines) + "\n"
