"""Draft each language's standards from the repo's own linter configs, for review.

``propose`` reads the linter configs at a revision (``forge.lintconfig``) and judges every
setting against Forge's standards for that language (the defaults merged with the repo's
reviewed ``.forge/standards/<language>.yaml``, if any). Each setting gets a status:

``adopted``
    applied in the proposal: a line length, a target version, or a code switched off whose
    Forge tier is cosmetic or hygiene. Forge then never flags what the linter allows.
``review``
    not applied: it would switch off a defect-tier check (likely bugs, security). The repo
    may mean it; a person adds it by hand if so.
``kept``
    not applied: it would switch off a check one of Forge's own rules names. Forge's rules
    win; disable the rule itself if that's intended.
``native``
    nothing to do: the pinned tool reads this file itself (``clippy.toml``, Cargo's
    ``[lints]``, ``.clang-tidy``'s ``CheckOptions``).
``recorded``
    no effect: Forge scores this with locked thresholds (complexity, naming) or doesn't
    check it at all; shown so the reviewer knows the repo's choice.
``not-needed``
    no effect: Forge doesn't run that check.

Deterministic: the same tree gives the same proposal. Nothing here writes the live
standards file; a person reviews the proposal and saves it. See docs/linter-configs.md.
"""

from __future__ import annotations

import copy
import subprocess
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Literal

import yaml

from forge import lintconfig, standards
from forge.lintconfig import LintConfigs, Semantics, Setting
from forge.runners.cpp import BASE_CHECKS
from forge.standards import Standards, Tier

Status = Literal["adopted", "review", "kept", "native", "recorded", "not-needed"]
_TIER_ORDER = {"evidence": 0, "cosmetic": 1, "hygiene": 2, "defect": 3}
_TIERS: tuple[Tier, ...] = ("cosmetic", "hygiene", "defect", "evidence")
_LOCKED = {
    "complexity": "Forge's Complexity and Readability dimensions use their own locked "
    "thresholds (spec/scoring)",
    "naming": "Forge's Readability dimension scores naming with its locked rules (spec/scoring)",
}


@dataclass
class Entry:
    """One setting from a linter config and what the proposal does with it."""

    setting: str
    value: Any
    source: str
    linter: str
    status: Status
    applied_as: str = ""
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "setting": self.setting,
            "value": self.value,
            "source": self.source,
            "linter": self.linter,
            "status": self.status,
        }
        if self.applied_as:
            out["applied_as"] = self.applied_as
        if self.note:
            out["note"] = self.note
        return out


@dataclass
class LanguageProposal:
    language: str
    override: dict[str, Any]  # the proposed .forge/standards/<language>.yaml
    entries: list[Entry] = field(default_factory=list)
    changed: bool = False  # whether the override differs from the reviewed one

    def document(self, revision: str) -> dict[str, Any]:
        doc = dict(self.override)
        doc["proposed_from"] = revision[:12]
        doc["adopted_from_linters"] = [e.as_dict() for e in self.entries]
        return doc


@dataclass
class Proposal:
    revision: str
    configs: LintConfigs
    languages: dict[str, LanguageProposal]


# --- judging one code ---------------------------------------------------------------


def _stem(code: str, semantics: Semantics) -> str:
    if semantics == "prefix":
        return "" if code == "ALL" else code
    if semantics == "glob":
        return code.split("*", 1)[0]
    return code


def _broad(code: str, semantics: Semantics) -> bool:
    return semantics == "prefix" or (semantics == "glob" and "*" in code)


def _ruff_reaches(prefix: str, other: str) -> bool:
    """Whether ruff prefix ``prefix`` reaches ``other`` (a rule code or a narrower prefix).

    A ruff prefix stops at the linter's name: ``E`` (pycodestyle) doesn't reach eradicate's
    ``ERA001``, ``S`` (bandit) doesn't reach ``SIM108``, ``F`` (pyflakes) doesn't reach
    ``FBT003``. Pylint is the one linter with a category letter after its name, so ``PL``
    reaches ``PLR0913``. The empty prefix (from ``ALL``) reaches everything.
    """
    if not other.startswith(prefix):
        return False
    rest = other[len(prefix) :]
    return not prefix or not rest[:1].isalpha() or prefix == "PL"


def _tier_of(stem: str, semantics: Semantics, tiers: standards.Tiers) -> Tier:
    """The Forge tier of ``stem``: the longest tier prefix that reaches it."""
    if semantics != "prefix":
        return tiers.classify(stem, default="hygiene")
    best: tuple[int, Tier] = (-1, "hygiene")
    for tier in _TIERS:
        for p in getattr(tiers, tier):
            if _ruff_reaches(p, stem) and len(p) > best[0]:
                best = (len(p), tier)
    return best[1]


def _within(stem: str, semantics: Semantics, other: str) -> bool:
    """Whether a broad ``stem`` (prefix or glob stem) includes ``other``."""
    if semantics == "prefix":
        return _ruff_reaches(stem, other)
    return other.startswith(stem)


def loosened_tier(code: str, semantics: Semantics, tiers: standards.Tiers) -> Tier:
    """The most serious Forge tier a switched-off ``code`` reaches."""
    stem = _stem(code, semantics)
    found = {_tier_of(stem, semantics, tiers)}
    if _broad(code, semantics):
        for tier in _TIERS:
            found |= {tier for p in getattr(tiers, tier) if _within(stem, semantics, p)}
    return max(found, key=lambda t: _TIER_ORDER[t])


def _covers(code: str, semantics: Semantics, other: str) -> bool:
    """Whether switching off ``code`` switches off ``other`` (a code or a family)."""
    if semantics == "prefix":
        return code == "ALL" or _ruff_reaches(code, other)
    if semantics == "glob":
        return fnmatchcase(other, code)
    return other == code


def _overlaps(code: str, semantics: Semantics, family: str) -> bool:
    """Whether ``code`` and a Forge family (a code prefix) share any check."""
    stem = _stem(code, semantics)
    if semantics == "prefix":
        return _ruff_reaches(stem, family) or _ruff_reaches(family, stem)
    if _broad(code, semantics):
        return stem.startswith(family) or family.startswith(stem)
    return stem.startswith(family)


@dataclass
class _Lang:
    """What Forge runs for one language's lint check, for judging a repo's setting."""

    families: list[str]  # code prefixes Forge's lint tool reports
    rule_codes: set[str]
    tiers: standards.Tiers
    native_tool: bool = False  # the pinned tool already honours the repo's switches


def _context(language: str, std: Standards) -> _Lang:
    tool = {
        "python": "ruff",
        "typescript": "eslint",
        "go": "go_vet",
        "rust": "clippy",
        "cpp": "clang_tidy",
    }[language]
    rule_codes = {c for r in std.active_rules() for c in r.codes_for(tool)}
    lint = std.checks.get("lint")
    if language == "python":
        families = list(lint.select) if lint else []
    elif language == "typescript":
        families = ["@typescript-eslint/"]  # typescript-eslint's recommendedTypeChecked
    elif language == "cpp":
        extra = list(lint.select) if lint else []
        families = [c.split("*", 1)[0] for c in (*BASE_CHECKS, *extra) if not c.startswith("-")]
    else:
        families = [""]  # every go vet analyzer; every clippy lint
    return _Lang(families, rule_codes, std.tiers, native_tool=language == "rust")


def judge(code: str, semantics: Semantics, ctx: _Lang) -> tuple[Status, str]:
    """What the proposal does with one switched-off ``code``, and why."""
    if code in ctx.rule_codes:
        return "kept", f"Forge's standards rule names {code}; disable that rule to drop it"
    runs = any(_overlaps(code, semantics, f) for f in ctx.families)
    named = sorted(c for c in ctx.rule_codes if _covers(code, semantics, c))
    if not runs:
        if named:
            return "kept", f"only Forge's rules use it ({', '.join(named)}); they stay"
        return "not-needed", "Forge doesn't run this check"
    if ctx.native_tool:
        return "native", "clippy applies Cargo's [lints] itself"
    tier = loosened_tier(code, semantics, ctx.tiers)
    if tier == "defect":
        return "review", "would switch off a defect-tier check; add it by hand if intended"
    note = f"{tier} tier"
    if named:
        note += f"; Forge's rules for {', '.join(named)} still apply"
    return "adopted", note


# --- turning settings into an override ----------------------------------------------


def _read_override(repo: Path, rev: str, language: str) -> dict[str, Any]:
    proc = subprocess.run(
        ["git", "-C", str(repo), "show", f"{rev}:.forge/standards/{language}.yaml"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return {}
    data = yaml.safe_load(proc.stdout)
    return data if isinstance(data, dict) else {}


def _uncovered_ruff(selected: list[str], families: list[str], tiers: standards.Tiers) -> list[str]:
    """Forge's ruff families an explicit ``select`` leaves out (one level of sub-prefix)."""
    known = sorted({p for t in _TIERS for p in getattr(tiers, t)})
    out: list[str] = []
    for family in families:
        if any(s == "ALL" or _ruff_reaches(s, family) for s in selected):
            continue
        if not any(_ruff_reaches(family, s) for s in selected):
            out.append(family)
            continue
        parts = [p for p in known if _ruff_reaches(family, p) and len(p) == len(family) + 1]
        out += [
            p
            for p in parts
            if not any(_ruff_reaches(p, s) or _ruff_reaches(s, p) for s in selected)
        ]
    return out


def _uncovered_glob(selected: list[str], families: list[str]) -> tuple[list[str], list[str]]:
    """(families a ``-*,…`` list leaves out entirely, families it enables only in part)."""
    off: list[str] = []
    partial: list[str] = []
    for family in families:
        pattern = f"{family}*"
        if any(fnmatchcase(pattern, s) for s in selected):
            continue
        (partial if any(s.startswith(family) for s in selected) else off).append(pattern)
    return off, partial


class _Builder:
    def __init__(self, language: str, std: Standards, override: dict[str, Any]) -> None:
        self.language = language
        self.ctx = _context(language, std)
        self.std = std
        self.override = copy.deepcopy(override)
        self.entries: list[Entry] = []
        lint = std.checks.get("lint")
        self.ignore: list[str] = list(lint.ignore) if lint else []
        self.per_file: dict[str, list[str]] = (
            {k: list(v) for k, v in lint.per_file_ignores.items()} if lint else {}
        )
        self.check_values: dict[str, dict[str, Any]] = {}

    def entry(
        self,
        s: Setting,
        status: Status,
        value: Any = None,
        applied_as: str = "",
        note: str = "",
        key: str | None = None,
    ) -> None:
        self.entries.append(
            Entry(
                key or s.key,
                s.value if value is None else value,
                s.source,
                s.linter,
                status,
                applied_as,
                note,
            )
        )

    def codes(
        self,
        s: Setting,
        codes: list[str],
        semantics: Semantics,
        pattern: str | None = None,
        note_prefix: str = "",
    ) -> None:
        for code in codes:
            status: Status
            note: str
            if self.language == "python" and code[:1] == "N" and code[1:2] in ("", *"0123456789"):
                status, note = "recorded", _LOCKED["naming"]
            else:
                status, note = judge(code, semantics, self.ctx)
            if note_prefix:
                note = f"{note_prefix}; {note}"
            applied = ""
            if status == "adopted":
                if pattern is None:
                    if code not in self.ignore:
                        self.ignore.append(code)
                    applied = "checks.lint.ignore"
                else:
                    target = self.per_file.setdefault(pattern, [])
                    if code not in target:
                        target.append(code)
                    applied = f"checks.lint.per_file_ignores[{pattern}]"
            value = s.value if s.key.endswith(f".{code.rsplit('::', 1)[-1]}") else code
            self.entries.append(Entry(s.key, value, s.source, s.linter, status, applied, note))

    def set_check(self, check: str, key: str, value: Any) -> None:
        self.check_values.setdefault(check, {})[key] = value

    def add(self, s: Setting) -> None:
        if s.kind in ("ignore", "per-file-ignore"):
            self.codes(s, s.codes, s.semantics, s.pattern)
        elif s.kind == "select":
            self._select(s)
        elif s.kind == "line-length":
            self._line_length(s)
        elif s.kind == "target-version":
            for check in ("lint", "format"):
                self.set_check(check, "target_version", s.codes[0])
            self.entry(
                s,
                "adopted",
                applied_as="checks.lint.target_version, checks.format.target_version",
                note=f"ruff --target-version {s.codes[0]}",
            )
        elif s.kind == "tool-off":
            self.entry(
                s,
                "review",
                note="the repo doesn't run go vet; Forge keeps it, since "
                "its defect-tier analyzers (copylocks, printf, …) catch real bugs",
            )
        elif s.kind in ("complexity", "naming"):
            status: Status = "native" if self.language in ("rust", "cpp") else "recorded"
            note = _LOCKED[s.kind]
            if status == "native":
                note = f"{s.linter} reads it itself; {note[0].lower()}{note[1:]}"
            self.entry(s, status, note=note)
        elif s.kind == "other-tool":
            self.entry(
                s, "not-needed", note=f"Forge's {self.language} lint is go vet, not {s.codes[0]}"
            )
        elif s.kind == "native":
            self.entry(s, "native", note=f"{s.linter} reads it from {s.source} itself")
        else:  # not-followed
            self.entry(s, "recorded", note="Forge doesn't follow this; review what it brings in")

    def _line_length(self, s: Setting) -> None:
        if self.language != "python":
            note = "Forge's checks for this language don't measure line length"
            self.entry(s, "recorded", note=note + " (the formatter's own config applies)")
            return
        value = int(s.value)
        if s.codes == ["E501"]:  # pycodestyle.max-line-length: E501 only
            self.set_check("lint", "line_length", value)
            self.entry(s, "adopted", applied_as="checks.lint.line_length", note="E501's limit")
            return
        self.set_check("format", "line_length", value)
        if "line_length" not in self.check_values.get("lint", {}):
            self.set_check("lint", "line_length", value)
            applied = "checks.lint.line_length, checks.format.line_length"
        else:
            applied = "checks.format.line_length"
        self.entry(s, "adopted", applied_as=applied)

    def _select(self, s: Setting) -> None:
        if self.language == "python":
            left_out = _uncovered_ruff(s.codes, self.ctx.families, self.ctx.tiers)
            if not left_out:
                self.entry(s, "not-needed", note="selects everything Forge runs")
                return
            self.codes(s, left_out, "prefix", note_prefix="left out by the repo's select")
        elif self.language == "cpp":
            off, partial = _uncovered_glob(s.codes, self.ctx.families)
            self.codes(s, off, "glob", note_prefix="left out by the repo's Checks")
            for pattern in partial:
                self.entries.append(
                    Entry(
                        s.key,
                        pattern,
                        s.source,
                        s.linter,
                        "review",
                        "",
                        "the repo enables part of this family; Forge keeps all of it",
                    )
                )
            if not off and not partial:
                self.entry(s, "not-needed", note="enables everything Forge runs")
        else:
            self.entry(s, "review", note="enables only some analyzers; Forge keeps the rest")

    def finish(self) -> tuple[dict[str, Any], bool]:
        lint = self.std.checks.get("lint")
        if lint is not None and self.ignore != list(lint.ignore):
            self.set_check("lint", "ignore", self.ignore)
        if lint is not None and self.per_file != lint.per_file_ignores:
            # the whole table: a check override replaces the default's table, not merges
            self.set_check("lint", "per_file_ignores", self.per_file)
        changed = False
        if self.check_values:
            checks = self.override.setdefault("checks", {})
            for check, values in sorted(self.check_values.items()):
                merged = {**checks.get(check, {}), **values}
                changed = changed or merged != checks.get(check)
                checks[check] = merged
        self.override.setdefault("language", self.language)
        return self.override, changed


def _order(override: dict[str, Any]) -> dict[str, Any]:
    first = (
        "language",
        "extends",
        "version",
        "files",
        "toolchain",
        "checks",
        "penalties",
        "tiers",
        "tests",
        "rules",
    )
    return {
        **{k: override[k] for k in first if k in override},
        **{k: v for k, v in override.items() if k not in first},
    }


def propose_from(configs: LintConfigs, overrides: dict[str, dict[str, Any]]) -> Proposal:
    """Judge parsed ``configs`` against Forge's standards (with each language's reviewed
    override from ``overrides``) and draft a proposal per language that has settings."""
    by_language: dict[str, list[Setting]] = {}
    for s in configs.settings:
        by_language.setdefault(s.language, []).append(s)
    languages: dict[str, LanguageProposal] = {}
    for language in sorted(by_language):
        override = overrides.get(language, {})
        builder = _Builder(language, standards.with_override(language, override), override)
        settings = sorted(by_language[language], key=lambda s: (s.source, s.key))
        # an explicit max-line-length for E501 wins over line-length for the lint check
        settings.sort(key=lambda s: s.kind == "line-length" and s.codes != ["E501"])
        for s in settings:
            builder.add(s)
        result, changed = builder.finish()
        if "extends" not in result:
            version = standards.with_override(language, None).version
            result["extends"] = f"forge:{language}@{version}"
        builder.entries.sort(key=lambda e: (e.source, e.setting, str(e.value)))
        languages[language] = LanguageProposal(language, _order(result), builder.entries, changed)
    return Proposal(configs.revision, configs, languages)


def propose(repo: Path, rev: str = "HEAD") -> Proposal:
    """Read the linter configs at ``rev`` and draft standards for review."""
    configs = lintconfig.read(repo, rev)
    langs = {s.language for s in configs.settings}
    overrides = {lang: _read_override(repo, configs.revision, lang) for lang in sorted(langs)}
    return propose_from(configs, overrides)


PROPOSAL_HEAD = (
    "# Proposed by `forge propose-standards` from this repo's own linter config. Nothing uses\n"
    "# this file until a person reviews it: check `adopted_from_linters` (each setting, its\n"
    "# source file and what Forge does with it; `review` ones are left out on purpose), then\n"
    "# save it as .forge/standards/{language}.yaml on the default branch.\n"
    "# See docs/linter-configs.md.\n"
)


def to_yaml(proposal: LanguageProposal, revision: str) -> str:
    """A language's proposal as YAML, after a comment saying it needs review."""
    body = yaml.safe_dump(proposal.document(revision), sort_keys=False, width=100)
    return PROPOSAL_HEAD.format(language=proposal.language) + body


def summary(proposal: Proposal) -> dict[str, Any]:
    """Everything the proposal found, as plain data (for --json and MCP)."""
    return {
        "revision": proposal.revision,
        "files": [
            {"path": f.path, "linter": f.linter, "status": f.status, "note": f.note}
            for f in proposal.configs.files
        ],
        "languages": {
            lang: {"changed": p.changed, "standards": p.document(proposal.revision)}
            for lang, p in proposal.languages.items()
        },
    }
