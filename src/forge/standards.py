"""Load per-language standards: Forge defaults merged with a repo's reviewed overrides.

Defaults live in ``standards/<language>.yaml`` (shipped inside the package as
``forge/_standards``). A repo overrides them in ``.forge/standards/<language>.yaml``:
``toolchain``, ``checks`` and ``penalties`` are merged key by key, and a rule with the
same ``id`` replaces the default rule entirely. The override may turn on shipped policy
packs (``packs:``, see ``forge.packs``); their rules sit between the defaults and the repo's
own rules.
"""

from __future__ import annotations

import hashlib
from importlib import resources
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from forge import globs, packs

Severity = Literal["block", "error", "warning", "info"]
RuleStatus = Literal["active", "proposed", "disabled"]


class CheckSpec(BaseModel):
    model_config = ConfigDict(extra="allow")

    tool: str | None = None
    cmd: str | None = None
    flags: list[str] = Field(default_factory=list)
    select: list[str] = Field(default_factory=list)
    config: str | None = None
    required: bool = False
    line_length: int | None = None
    # Codes the repo's own linter deliberately allows everywhere (adopted from its config).
    # Ruff codes are prefixes, other tools' are exact names or globs (``modernize-*``).
    # A code an active rule names is never suppressed: Forge's rules win.
    ignore: list[str] = Field(default_factory=list)
    target_version: str | None = None  # Python: ruff's target-version, e.g. py39
    include_dirs: list[str] = Field(default_factory=list)
    per_file_ignores: dict[str, list[str]] = Field(default_factory=dict)


Tier = Literal["defect", "hygiene", "cosmetic", "evidence"]


class Tiers(BaseModel):
    """How much a finding matters, by code prefix. The longest matching prefix wins."""

    cosmetic: list[str] = Field(default_factory=list)
    hygiene: list[str] = Field(default_factory=list)
    defect: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)

    def classify(self, code: str, default: Tier) -> Tier:
        best: tuple[int, Tier] = (-1, default)
        for tier in ("cosmetic", "hygiene", "defect", "evidence"):
            for prefix in getattr(self, tier):
                if code.startswith(prefix) and len(prefix) > best[0]:
                    best = (len(prefix), tier)
        return best[1]


class TestsSpec(BaseModel):
    """Which files are tests, and how Forge runs them for trusted test evidence."""

    paths: list[str] = Field(default_factory=list)
    # Files the test run takes from the target branch, not the PR. Defaults to ``paths``.
    trusted: list[str] | None = None
    # Test runner: pytest, go-test, cargo-test, jest, vitest or ctest (None: auto-detect).
    tool: str | None = None
    # Shell commands run before the tests (install dependencies, build). None: defaults.
    setup: list[str] | None = None
    # Test command; ``{report}`` is replaced by the directory for the runner's report.
    run: str | None = None

    def trusted_paths(self) -> list[str]:
        """Files the test run takes from the target branch."""
        return self.paths if self.trusted is None else self.trusted


class Rule(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    title: str
    description: str
    rationale: str
    severity: Severity
    check: dict[str, Any]
    paths: list[str] = Field(default_factory=lambda: ["**"])
    exclude: list[str] = Field(default_factory=list)
    status: RuleStatus = "active"
    owner: str | None = None
    reviewed: str | None = None

    @field_validator("reviewed", mode="before")
    @classmethod
    def _date_to_str(cls, value: object) -> object:
        return None if value is None else str(value)

    def applies_to(self, path: str) -> bool:
        return globs.match_any(path, self.paths) and not globs.match_any(path, self.exclude)

    def codes_for(self, tool: str) -> list[str]:
        # standards keys use underscores (clang_tidy, go_vet); tool names may use dashes
        codes = self.check.get(tool, self.check.get(tool.replace("-", "_"), []))
        return [str(c) for c in codes] if isinstance(codes, list) else []


class Standards(BaseModel):
    model_config = ConfigDict(extra="allow")

    language: str
    version: str = "0"
    extends: str | None = None
    files: list[str]
    toolchain: dict[str, str] = Field(default_factory=dict)
    checks: dict[str, CheckSpec] = Field(default_factory=dict)
    penalties: dict[str, int] = Field(default_factory=dict)
    tiers: Tiers = Field(default_factory=Tiers)
    tests: TestsSpec = Field(default_factory=TestsSpec)
    rules: list[Rule] = Field(default_factory=list)

    def active_rules(self) -> list[Rule]:
        return [r for r in self.rules if r.status == "active"]

    def covers(self, path: str) -> bool:
        return globs.match_any(path, self.files)


class LoadedStandards(BaseModel):
    standards: Standards
    sources: dict[str, str]  # source name -> sha256 of its bytes


def available_languages() -> list[str]:
    root = resources.files("forge").joinpath("_standards")
    if not root.is_dir():  # running from a source checkout without installing
        return sorted(p.stem for p in _source_defaults_dir().glob("*.yaml"))
    return sorted(p.name.removesuffix(".yaml") for p in root.iterdir() if p.name.endswith(".yaml"))


def _source_defaults_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "standards"


def _default_bytes(language: str) -> bytes:
    # ``language`` becomes part of a file path: a name that isn't one of the shipped
    # languages (``../x``, an absolute path) would read some other .yaml file.
    if language not in available_languages():
        raise ValueError(f"unknown language {language!r}; have {available_languages()}")
    packaged = resources.files("forge").joinpath("_standards", f"{language}.yaml")
    if packaged.is_file():
        return packaged.read_bytes()
    return (_source_defaults_dir() / f"{language}.yaml").read_bytes()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key in ("toolchain", "penalties", "tiers", "tests"):
        if key in override:
            merged[key] = {**base.get(key, {}), **override[key]}
    if "checks" in override:
        checks = {k: dict(v) for k, v in base.get("checks", {}).items()}
        for name, spec in override["checks"].items():
            checks[name] = {**checks.get(name, {}), **spec}
        merged["checks"] = checks
    if "rules" in override:
        by_id = {r["id"]: r for r in base.get("rules", [])}
        order = [r["id"] for r in base.get("rules", [])]
        for rule in override["rules"]:
            if rule["id"] not in by_id:
                order.append(rule["id"])
            by_id[rule["id"]] = rule
        merged["rules"] = [by_id[i] for i in order]
    for key in ("files", "version", "extends"):
        if key in override:
            merged[key] = override[key]
    return merged


def load(language: str, repo_root: Path | None = None) -> LoadedStandards:
    """Load the default standards for ``language`` merged with the repo's override, if any."""
    default_raw = _default_bytes(language)
    data: dict[str, Any] = yaml.safe_load(default_raw)
    sources = {f"forge:{language}": _sha(default_raw)}
    if repo_root is not None:
        override_path = repo_root / ".forge" / "standards" / f"{language}.yaml"
        if override_path.is_file():
            override_raw = override_path.read_bytes()
            override = yaml.safe_load(override_raw) or {}
            data, pack_sources = packs.apply(language, data, override)
            sources.update(pack_sources)
            data = _merge(data, override)
            sources[f".forge/standards/{language}.yaml"] = _sha(override_raw)
    return LoadedStandards(standards=Standards.model_validate(data), sources=sources)


def with_override(language: str, override: dict[str, Any] | None) -> Standards:
    """The default standards for ``language`` merged with an override given as data.

    Used to judge a *proposed* override before anyone saves it as the live file.
    """
    data: dict[str, Any] = yaml.safe_load(_default_bytes(language))
    if override:
        data = _merge(data, override)
    return Standards.model_validate(data)
