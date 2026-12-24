"""Scanner coverage: which languages and file kinds a PR changes that no security scanner
covers.

Two sources say what covers a file kind: the trusted SARIF reports given to ``forge score
--sarif`` (the scanners that ran on this PR) and the CI files at the trusted revision (the
scanners the repo has set up). A kind that neither covers is a gap. The result is shown on
the scorecard and never scored or gated. See docs/scanner-coverage.md.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from pydantic import BaseModel, Field

from forge import gitutil, sarif

Status = Literal["covered", "configured", "uncovered"]
Covers = dict[str, set[str]]  # scanner name -> file kinds it covers

SECRETS = "secrets"  # every changed file can hold a secret, whatever its language

_EXT = {
    ".py": "python", ".pyi": "python",
    ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".tsx": "typescript", ".mts": "typescript", ".cts": "typescript",
    ".go": "go", ".java": "java", ".kt": "kotlin", ".kts": "kotlin", ".scala": "scala",
    ".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp", ".cxx": "cpp", ".hpp": "cpp",
    ".hh": "cpp", ".hxx": "cpp", ".cs": "csharp", ".rb": "ruby", ".php": "php",
    ".rs": "rust", ".swift": "swift", ".sh": "shell", ".bash": "shell", ".tf": "terraform",
}  # fmt: skip

_MANIFESTS = {
    "requirements.txt", "pyproject.toml", "poetry.lock", "pipfile", "pipfile.lock", "uv.lock",
    "package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "go.mod", "go.sum",
    "cargo.toml", "cargo.lock", "pom.xml", "build.gradle", "build.gradle.kts",
    "gradle.lockfile", "gemfile", "gemfile.lock", "composer.json", "composer.lock",
    "packages.lock.json", "package.resolved", "conanfile.txt", "vcpkg.json",
}  # fmt: skip

# Third-party and generated code is never the PR author's work.
_SKIP_DIRS = {".git", "node_modules", "vendor", "third_party", "target", "build", "dist",
              "out", ".venv", "__pycache__"}  # fmt: skip

_ALL_CODE = frozenset(_EXT.values()) - {"terraform"}

AREAS = tuple(sorted(_ALL_CODE | {"terraform", "dockerfile", "dependencies", "github-actions",
                                  SECRETS}))  # fmt: skip


def area_of(path: str) -> str | None:
    """The file kind a scanner would have to cover, or None for a kind Forge doesn't track."""
    parts = PurePosixPath(path)
    if any(part in _SKIP_DIRS for part in parts.parts[:-1]):
        return None
    name = parts.name.lower()
    if "/.github/workflows/" in f"/{path}" and name.endswith((".yml", ".yaml")):
        return "github-actions"
    if name == "dockerfile" or name.startswith("dockerfile.") or name.endswith(".dockerfile"):
        return "dockerfile"
    if name in _MANIFESTS or re.fullmatch(r"requirements[-_.\w]*\.txt", name):
        return "dependencies"
    return _EXT.get(parts.suffix.lower())


@dataclass(frozen=True)
class Scanner:
    """A scanner Forge knows: the names it reports under, how CI files mention it, and the
    file kinds it can scan."""

    name: str
    reports_as: tuple[str, ...]  # normalised SARIF tool.driver.name fragments
    ci: tuple[str, ...]  # regexes over a CI file's lower-cased text
    covers: frozenset[str]


_SAST = frozenset({"python", "javascript", "typescript", "go", "java", "kotlin", "c", "cpp",
                   "csharp", "ruby", "php", "rust", "swift", "scala"})  # fmt: skip

# What each scanner *can* scan, not which rules a repo turned on. CodeQL is resolved per
# run (its languages are named in the report and in CI), so it isn't in this table.
SCANNERS: tuple[Scanner, ...] = (
    Scanner("Semgrep", ("semgrep",), (r"\bsemgrep\b",),
            _SAST | {"shell", "terraform", "dockerfile", "github-actions"}),
    Scanner("Bandit", ("bandit",), (r"\bbandit\b",), frozenset({"python"})),
    Scanner("gosec", ("gosec",), (r"\bgosec\b",), frozenset({"go"})),
    Scanner("Brakeman", ("brakeman",), (r"\bbrakeman\b",), frozenset({"ruby"})),
    Scanner("Psalm", ("psalm",), (r"\bpsalm\b.*--taint",), frozenset({"php"})),
    Scanner("SpotBugs", ("spotbugs", "findsecbugs"), (r"findsecbugs",),
            frozenset({"java", "kotlin", "scala"})),
    Scanner("Flawfinder", ("flawfinder",), (r"\bflawfinder\b",), frozenset({"c", "cpp"})),
    Scanner("ShellCheck", ("shellcheck",), (r"\bshellcheck\b",), frozenset({"shell"})),
    Scanner("Snyk Code", ("snykcode",), (r"snyk\s+code\s+test",), _SAST - {"rust"}),
    Scanner("Snyk Open Source", ("snykopensource",), (r"snyk\s+test\b",),
            frozenset({"dependencies"})),
    Scanner("Trivy", ("trivy",), (r"\btrivy\b",),
            frozenset({"dependencies", "dockerfile", "terraform", SECRETS})),
    Scanner("Checkov", ("checkov",), (r"\bcheckov\b",),
            frozenset({"terraform", "dockerfile", "github-actions"})),
    Scanner("tfsec", ("tfsec",), (r"\btfsec\b",), frozenset({"terraform"})),
    Scanner("KICS", ("kics",), (r"\bkics\b",), frozenset({"terraform", "dockerfile"})),
    Scanner("Hadolint", ("hadolint",), (r"\bhadolint\b",), frozenset({"dockerfile"})),
    Scanner("zizmor", ("zizmor",), (r"\bzizmor\b",), frozenset({"github-actions"})),
    Scanner("osv-scanner", ("osvscanner",), (r"osv-scanner",), frozenset({"dependencies"})),
    Scanner("Grype", ("grype",), (r"\bgrype\b",), frozenset({"dependencies"})),
    Scanner("pip-audit", ("pipaudit",), (r"pip-audit",), frozenset({"dependencies"})),
    Scanner("OWASP Dependency-Check", ("dependencycheck",), (r"dependency-check",),
            frozenset({"dependencies"})),
    Scanner("Dependency review", ("dependencyreview",), (r"dependency-review-action",),
            frozenset({"dependencies"})),
    Scanner("gitleaks", ("gitleaks",), (r"\bgitleaks\b",), frozenset({SECRETS})),
    Scanner("TruffleHog", ("trufflehog",), (r"\btrufflehog\b",), frozenset({SECRETS})),
    Scanner("detect-secrets", ("detectsecrets",), (r"detect-secrets",), frozenset({SECRETS})),
)  # fmt: skip

# CodeQL's language identifiers and the file kinds each one analyses.
CODEQL_LANGUAGES = {
    "python": {"python"}, "javascript": {"javascript", "typescript"},
    "typescript": {"javascript", "typescript"},
    "javascript-typescript": {"javascript", "typescript"}, "go": {"go"},
    "java": {"java", "kotlin"}, "kotlin": {"java", "kotlin"}, "java-kotlin": {"java", "kotlin"},
    "c": {"c", "cpp"}, "cpp": {"c", "cpp"}, "c-cpp": {"c", "cpp"}, "csharp": {"csharp"},
    "ruby": {"ruby"}, "swift": {"swift"}, "rust": {"rust"}, "actions": {"github-actions"},
}  # fmt: skip

CI_FILES = (".gitlab-ci.yml", "bitbucket-pipelines.yml", ".circleci/config.yml")


class Area(BaseModel):
    """One file kind the PR changes and what covers it."""

    area: str
    files: list[str]
    reports: list[str] = Field(default_factory=list, description="scanners that ran on it")
    configured: list[str] = Field(default_factory=list,
                                  description="set up in CI, not in the evidence")  # fmt: skip
    status: Status


class Coverage(BaseModel):
    """What the scanners cover of a PR's changes. Informational: never a score or a gate."""

    areas: list[Area]
    tools: list[str] = Field(description="scanners in the SARIF evidence")
    ci_scanners: list[str] = Field(description="scanners named in CI files at the trusted ref")
    unrecognized: list[str] = Field(description="SARIF tools Forge has no coverage for")
    notes: list[str] = Field(default_factory=list)

    @property
    def gaps(self) -> list[str]:
        return [a.area for a in self.areas if a.status == "uncovered"]


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def known(name: str, extra: dict[str, frozenset[str]]) -> tuple[str, frozenset[str]] | None:
    """The scanner a SARIF tool name belongs to, and what it covers."""
    key = _norm(name)
    for custom, covers in extra.items():
        if _norm(custom) == key:
            return custom, covers
    for scanner in SCANNERS:
        if any(fragment in key for fragment in scanner.reports_as):
            return scanner.name, scanner.covers
    return None


def parse_extra(specs: list[str]) -> dict[str, frozenset[str]]:
    """``NAME=area,area`` pairs from the command line; ValueError names a bad one."""
    out: dict[str, frozenset[str]] = {}
    for spec in specs:
        name, sep, areas = spec.partition("=")
        wanted = {a.strip().lower() for a in areas.split(",") if a.strip()}
        unknown = sorted(wanted - set(AREAS))
        if not sep or not name.strip() or not wanted or unknown:
            bad = f"; unknown {unknown}" if unknown else ""
            raise ValueError(f"{spec!r}: expected NAME=area,area with areas from "
                             f"{', '.join(AREAS)}{bad}")  # fmt: skip
        out[name.strip()] = frozenset(wanted)
    return out


def _uris(run: dict[str, Any]) -> list[str]:
    """Files a run says it looked at: its artifacts and its results' locations."""
    places = [a.get("location") or {} for a in run.get("artifacts") or []]
    for res in run.get("results") or []:
        places += [(loc.get("physicalLocation") or {}).get("artifactLocation") or {}
                   for loc in res.get("locations") or []]  # fmt: skip
    return [sarif._norm(str(p["uri"])) for p in places if p.get("uri")]


def _codeql_run(run: dict[str, Any]) -> set[str]:
    tool = run.get("tool") or {}
    names = [str(e.get("name") or "") for e in tool.get("extensions") or []]
    names.append(str((run.get("automationDetails") or {}).get("id") or ""))
    found: set[str] = set()
    for text in names:
        for word in re.findall(r"[a-z][a-z+#-]*", text.lower()):
            found |= CODEQL_LANGUAGES.get(word.removesuffix("-queries").removesuffix("-all"),
                                          set())  # fmt: skip
    return found


def _run_covers(name: str, run: dict[str, Any],
                extra: dict[str, frozenset[str]]) -> tuple[str, set[str], bool]:  # fmt: skip
    """The scanner behind one SARIF run, what it covers, and whether Forge knows it.

    A known scanner covers what the table says, whatever files its results name (gitleaks
    reporting on a .py file doesn't analyse Python). An unknown one covers only the kinds
    of files it reported on, since that much is shown by the report itself."""
    if _norm(name) == "codeql":
        seen = {area_of(u) for u in _uris(run)} - {None, SECRETS}
        return "CodeQL", _codeql_run(run) | {a for a in seen if a}, True
    found = known(name, extra)
    if found is not None:
        return found[0], set(found[1]), True
    seen = {area_of(u) for u in _uris(run)}
    return name, {a for a in seen if a}, False


def from_reports(reports: list[Path],
                 extra: dict[str, frozenset[str]]) -> tuple[Covers, list[str]]:  # fmt: skip
    """What the SARIF reports cover, per scanner, and the tools Forge didn't recognise."""
    covers: dict[str, set[str]] = {}
    unknown: set[str] = set()
    for report in reports:
        data = json.loads(report.read_text(encoding="utf-8"))
        for run in data.get("runs") or []:
            driver = (run.get("tool") or {}).get("driver") or {}
            name, areas, recognised = _run_covers(str(driver.get("name") or "unknown"), run,
                                                  extra)  # fmt: skip
            covers.setdefault(name, set()).update(areas)
            if not recognised:
                unknown.add(name)
    return covers, sorted(unknown)


def _codeql_ci(text: str) -> set[str]:
    """CodeQL languages named on the lines of a CI file that mention a language."""
    found: set[str] = set()
    for line in text.splitlines():
        if "language" in line:
            for word in re.findall(r"[a-z][a-z+#-]*", line):
                found |= CODEQL_LANGUAGES.get(word, set())
    return found


def _codeql_setup(path: str, text: str, covers: Covers, notes: list[str]) -> None:
    if "codeql-action/" not in text:
        return
    langs = _codeql_ci(text)
    covers.setdefault("CodeQL", set()).update(langs)
    if not langs:
        notes.append(f"CodeQL is set up in {path} but its languages couldn't be read")


def from_ci(texts: dict[str, str]) -> tuple[Covers, list[str]]:
    """Scanners the CI files set up and what they'd cover, plus notes on what's unclear."""
    covers: Covers = {}
    notes: list[str] = []
    for path, raw in sorted(texts.items()):
        text = raw.lower()
        _codeql_setup(path, text, covers, notes)
        for scanner in SCANNERS:
            if any(re.search(pattern, text) for pattern in scanner.ci):
                covers.setdefault(scanner.name, set()).update(scanner.covers)
    return covers, notes


def ci_texts(repo: Path, rev: str) -> dict[str, str]:
    """CI files at a trusted revision: GitHub workflows, GitLab, Bitbucket and CircleCI."""
    listed = gitutil.run_git(repo, "ls-tree", "-r", "--name-only", rev, "--",
                             ".github/workflows", *CI_FILES)  # fmt: skip
    paths = [p for p in listed.splitlines()
             if p in CI_FILES or p.endswith((".yml", ".yaml"))]  # fmt: skip
    return {p: gitutil.run_git(repo, "show", f"{rev}:{p}") for p in paths}


def analyse(changed: list[str], reports: dict[str, set[str]], ci: dict[str, set[str]],
            unrecognized: list[str] | None = None,
            notes: list[str] | None = None) -> Coverage:  # fmt: skip
    """Each file kind the PR changes, and which scanners ran on it or are set up for it."""
    by_area: dict[str, list[str]] = {}
    for path in sorted(changed):
        area = area_of(path)
        if area is not None:
            by_area.setdefault(area, []).append(path)
    if changed:
        by_area[SECRETS] = sorted(changed)
    areas = [_area(area, files, reports, ci) for area, files in sorted(by_area.items())]
    return Coverage(areas=areas, tools=sorted(reports), ci_scanners=sorted(ci),
                    unrecognized=unrecognized or [], notes=notes or [])  # fmt: skip


def _area(area: str, files: list[str], reports: dict[str, set[str]],
          ci: dict[str, set[str]]) -> Area:  # fmt: skip
    ran = sorted(name for name, covers in reports.items() if area in covers)
    configured = sorted(name for name, covers in ci.items() if area in covers and name not in ran)
    status: Status = "covered" if ran else "configured" if configured else "uncovered"
    return Area(area=area, files=files, reports=ran, configured=configured, status=status)


def collect(repo: Path, base: str, head: str, sarif_paths: list[Path],
            policy_ref: str | None = None, use_merge_base: bool = True,
            extra: dict[str, frozenset[str]] | None = None) -> Coverage:  # fmt: skip
    """Scanner coverage of a PR. CI files are read at ``policy_ref`` (default: ``base``),
    never at the PR's head, so a PR can't claim coverage by editing a workflow."""
    head_sha = gitutil.resolve(repo, head)
    target = gitutil.resolve(repo, base)
    trusted = gitutil.resolve(repo, policy_ref) if policy_ref else target
    compare = gitutil.merge_base(repo, target, head_sha) if use_merge_base else target
    reports, unknown = from_reports(sarif_paths, extra or {})
    ci, notes = from_ci(ci_texts(repo, trusted))
    if unknown:
        notes.append("unrecognised SARIF tools count only for the files they report on; "
                     "name what they cover with --scanner-covers NAME=area,area")  # fmt: skip
    return analyse(gitutil.changed_files(repo, compare, head_sha), reports, ci, unknown, notes)


_STATUS = {"covered": "scanned", "configured": "set up in CI, no report", "uncovered": "**gap**"}


def summary(cov: Coverage) -> str:
    """One line: how many changed file kinds have no scanner, and which."""
    if not cov.areas:
        return "no changed files a scanner would cover"
    gaps = cov.gaps
    if not gaps:
        return f"every changed file kind ({len(cov.areas)}) has a scanner"
    verb = "has" if len(gaps) == 1 else "have"
    return f"{len(gaps)} of {len(cov.areas)} changed file kinds {verb} no scanner: " + ", ".join(
        gaps
    )


def markdown(cov: Coverage) -> str:
    """The scorecard section. Says plainly that it is never part of the score or gate."""
    text = summary(cov)
    lines = ["", "### Scanner coverage (informational)", "",
             f"{text[0].upper()}{text[1:]}. Shown only; not scored or gated.", ""]  # fmt: skip
    if cov.areas:
        lines += ["| File kind | Files | Scanned by | Status |", "|---|---|---|---|"]
        for a in cov.areas:
            shown = ", ".join(f"`{f}`" for f in a.files[:3])
            more = f" +{len(a.files) - 3}" if len(a.files) > 3 else ""
            who = ", ".join(a.reports) or ", ".join(a.configured) or "none"
            lines.append(f"| {a.area} | {shown}{more} | {who} | {_STATUS[a.status]} |")
        lines.append("")
    lines += [f"- {note}" for note in cov.notes]
    if cov.unrecognized:
        lines.append(f"- Unrecognised SARIF tools: {', '.join(cov.unrecognized)}")
    return "\n".join(lines) + "\n"
