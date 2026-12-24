"""Drop lint findings for codes a repo's standards say its own linter deliberately allows.

The codes come from ``checks.lint.ignore`` (everywhere) and ``checks.lint.per_file_ignores``
(by path), usually adopted from the repo's linter config by ``forge propose-standards``
and reviewed by a person. Two limits keep this from becoming a way around Forge:

* only ``lint`` findings are dropped, never type errors, test integrity or format;
* a code an active standards rule names is never dropped. Forge's rules win; to stop one,
  a person sets the rule's ``status: disabled``.

Ruff codes are prefixes (``E5`` covers ``E501``), as ruff reads them: a prefix stops at the
linter's name, so ``E`` (pycodestyle) doesn't reach eradicate's ``ERA001``, and nothing reaches
ruff's syntax errors, which no ignore switches off. Other tools' codes
are exact names, or globs such as clang-tidy's ``modernize-*``. Python's per-file ignores
are left to ruff itself (the runner passes them), so their globs keep ruff's meaning.
"""

from __future__ import annotations

import re
from fnmatch import fnmatchcase

from forge import globs
from forge.findings import Finding
from forge.standards import Standards

# A ruff rule code: the linter's letters, then digits (E501, ERA001, PLR0913, RUF100).
_RUFF_RULE = re.compile(r"[A-Z]+[0-9]+")


def covers(entry: str, code: str, tool: str) -> bool:
    """Whether an ignore ``entry`` covers a finding ``code`` reported by ``tool``."""
    if tool == "ruff":
        return _ruff_covers(entry, code)
    return fnmatchcase(code, entry)


def _ruff_covers(entry: str, code: str) -> bool:
    if not _RUFF_RULE.fullmatch(code):
        return False  # invalid-syntax: ruff reports it whatever its config ignores
    if entry == "ALL":
        return True
    if not code.startswith(entry):
        return False
    # A letter after the prefix means another linter (E vs ERA001, A vs ASYNC100). Pylint is
    # the one linter with a category letter after its name: PL covers PLR0913.
    rest = code[len(entry) :]
    return not rest[:1].isalpha() or entry == "PL"


def _protected(finding: Finding, standards: Standards) -> bool:
    return any(
        finding.code in rule.codes_for(finding.tool) and rule.applies_to(finding.path)
        for rule in standards.active_rules()
    )


def allowed(finding: Finding, standards: Standards) -> bool:
    """True when the standards say the repo deliberately allows this lint finding."""
    spec = standards.checks.get("lint")
    if spec is None or finding.kind != "lint" or _protected(finding, standards):
        return False
    if any(covers(entry, finding.code, finding.tool) for entry in spec.ignore):
        return True
    if finding.tool == "ruff":
        return False  # ruff applies its own per-file ignores
    return any(
        globs.match(finding.path, pattern)
        and any(covers(entry, finding.code, finding.tool) for entry in codes)
        for pattern, codes in spec.per_file_ignores.items()
    )


def apply(findings: list[Finding], standards: Standards) -> list[Finding]:
    """The findings without the ones the repo's adopted linter settings allow."""
    spec = standards.checks.get("lint")
    if spec is None or not (spec.ignore or spec.per_file_ignores):
        return findings
    return [f for f in findings if not allowed(f, standards)]
