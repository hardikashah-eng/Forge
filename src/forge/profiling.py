"""Draft a risk profile from the repository itself: ``scan`` measures, ``propose`` drafts.

Nothing here is a verdict. ``scan`` reads git history and the tree at one revision
(history before that revision only, "now" fixed to its commit time, so the same clone always
gives the same result) and ``propose`` turns it into a *proposed* profile: a criticality
score per area, each with its evidence and a confidence. A person reviews it and commits it
as ``.forge/risk-profile.yaml``; until then Risk doesn't use it. See docs/risk-profile.md.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from forge import codemodel, codeowners, gitpaths, globs

DAY = 86_400
# History profiling also supports languages without a syntax model.
PROFILE_ONLY = (".java", ".kt", ".swift")
TEST_PATHS = ["tests/**", "test/**", "**/tests/**", "**/test/**", "**/*_test.go",
              "**/*_test.py", "**/test_*.py", "**/*.test.ts", "**/*.spec.ts", "**/*.test.js",
              "**/*.test.mjs", "**/*.test.cjs",
              "**/*.spec.js", "**/*.spec.mjs", "**/*.spec.cjs",
              "**/__tests__/**"]  # fmt: skip
SKIP_PATHS = ["**/vendor/**", "**/node_modules/**", "**/third_party/**", "**/generated/**",
              "docs/**", "examples/**"]  # fmt: skip
BUGFIX = re.compile(r"\b(fix|fixes|fixed|bug|hotfix|regression|revert)\b", re.IGNORECASE)
SENSITIVE = re.compile(
    r"(auth|login|password|secret|token|crypt|key|security|permission|acl|payment|billing|"
    r"migration|schema|safety|brake|steer|control|kernel|firmware|release|deploy)",
    re.IGNORECASE,
)
WEIGHTS = {"bugfix": 0.35, "churn": 0.20, "fan_in": 0.20, "sensitive": 0.15, "owned": 0.10}


@dataclass
class FileStats:
    path: str
    lines: int = 0
    commits: int = 0  # in the window
    churn: int = 0  # commits in the last 90 days
    bugfix: int = 0
    fan_in: int = 0
    tested: bool = False
    owned: bool = False


@dataclass
class AreaStats:
    area: str
    files: list[FileStats] = field(default_factory=list)

    @property
    def commits(self) -> int:
        return sum(f.commits for f in self.files)

    def total(self, name: str) -> int:
        return sum(int(getattr(f, name)) for f in self.files)

    @property
    def fan_in(self) -> int:
        return max((f.fan_in for f in self.files), default=0)


@dataclass
class Scan:
    revision: str
    window_days: int
    files: list[FileStats]
    areas: list[AreaStats]
    eligible_files: int = 0


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout


def area_of(path: str, depth: int) -> str:
    """The directory a file is grouped under: ``depth`` levels, not counting a leading
    ``src/`` or ``lib/`` (so ``src/pkg/sub/x.py`` is in ``src/pkg/sub`` at depth 2)."""
    parts = PurePosixPath(path).parts[:-1]
    keep = depth + 1 if parts and parts[0] in ("src", "lib") else depth
    return "/".join(parts[:keep]) or "."


def _history(repo: Path, rev: str, since: int, recent: int) -> dict[str, list[int]]:
    """path -> [commits in window, commits in the last 90 days, bug-fix commits]."""
    raw = _git(repo, "log", "-z", "--no-merges", "--format=\x1e%ct\x1f%s", "--name-only",
               f"--since={since}", rev)  # fmt: skip
    stats: dict[str, list[int]] = {}
    for header, names in gitpaths.log_records(raw):
        when, _, subject = header.partition("\x1f")
        fix = bool(BUGFIX.search(subject))
        for name in names:
            row = stats.setdefault(name, [0, 0, 0])
            row[0] += 1
            row[1] += int(when) >= recent
            row[2] += fix
    return stats


def _texts(repo: Path, rev: str, paths: list[str]) -> dict[str, str]:
    """File contents at ``rev``, read in one ``git cat-file --batch`` call."""
    request = "".join(f"{rev}:{p}\n" for p in paths).encode()
    raw = subprocess.run(["git", "-C", str(repo), "cat-file", "--batch"], input=request,
                         capture_output=True, check=True).stdout  # fmt: skip
    out: dict[str, str] = {}
    pos = 0
    for path in paths:
        end = raw.index(b"\n", pos)
        header = raw[pos:end].split()
        pos = end + 1
        if len(header) < 3 or header[1] != b"blob":
            out[path] = ""
            continue
        size = int(header[2])
        out[path] = raw[pos : pos + size][:200_000].decode("utf-8", "replace")
        pos += size + 1
    return out


def _fan_in(texts: dict[str, str]) -> dict[str, int]:
    """How many other files mention each file's name (stem of four or more characters)."""
    words = {p: set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", t)) for p, t in texts.items()}
    stems: dict[str, list[str]] = {}
    for p in texts:
        stem = PurePosixPath(p).stem
        if len(stem) >= 4 and stem not in ("__init__", "index", "main", "utils", "types"):
            stems.setdefault(stem, []).append(p)
    counts = dict.fromkeys(texts, 0)
    for stem, owners in stems.items():
        users = sum(1 for p, w in words.items() if stem in w and p not in owners)
        for p in owners:
            counts[p] = users
    return counts


def _codeowners(repo: Path, rev: str) -> list[str]:
    for rel in (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS"):
        try:
            return codeowners.globs(_git(repo, "show", f"{rev}:{rel}"))
        except subprocess.CalledProcessError:
            continue
    return []


def scan(repo: Path, rev: str = "HEAD", window_days: int = 365, depth: int = 2,
         max_files: int = 5000) -> Scan:  # fmt: skip
    """Measure every code file at ``rev`` from the tree and the history before it."""
    sha = _git(repo, "rev-parse", rev).strip()
    now = int(_git(repo, "show", "-s", "--format=%ct", sha).strip())
    listing = _git(repo, "ls-tree", "-r", "-z", "--name-only", sha)
    tree = sorted(p for p in gitpaths.split_paths(listing)
                  if (codemodel.language_of(p) is not None or p.endswith(PROFILE_ONLY))
                  and not globs.match_any(p, SKIP_PATHS))  # fmt: skip
    eligible = [p for p in tree if not globs.match_any(p, TEST_PATHS)]
    code = eligible[:max_files]
    tests = [p for p in tree if globs.match_any(p, TEST_PATHS)]
    history = _history(repo, sha, now - window_days * DAY, now - 90 * DAY)
    texts = _texts(repo, sha, code + tests[:max_files])
    fan_in = _fan_in(texts)
    test_words = set().union(*(set(re.findall(r"\w+", texts[t])) for t in tests if t in texts))
    owned = _codeowners(repo, sha)
    files: list[FileStats] = []
    for path in code:
        commits, churn, fixes = history.get(path, [0, 0, 0])
        files.append(FileStats(path, texts[path].count("\n"), commits, churn, fixes,
                               fan_in.get(path, 0), PurePosixPath(path).stem in test_words,
                               globs.match_any(path, owned)))  # fmt: skip
    areas: dict[str, AreaStats] = {}
    for f in files:
        areas.setdefault(area_of(f.path, depth), AreaStats(area_of(f.path, depth))).files.append(f)
    return Scan(sha, window_days, files, [areas[k] for k in sorted(areas)], len(eligible))


# Anchors: the value at which a signal counts in full (a file, over the scan window).
ANCHORS = {"bugfix": 8.0, "churn": 10.0, "fan_in": 30.0}


def file_score(f: FileStats) -> float:
    """Criticality estimate for one file, 0.1..1.0 in steps of 0.1."""
    signal = {
        "bugfix": min(1.0, f.bugfix / ANCHORS["bugfix"]),
        "churn": min(1.0, f.churn / ANCHORS["churn"]),
        "fan_in": min(1.0, f.fan_in / ANCHORS["fan_in"]),
        "sensitive": 1.0 if SENSITIVE.search(f.path) else 0.0,
        "owned": 1.0 if f.owned else 0.0,
    }
    return round(0.1 + 0.9 * sum(WEIGHTS[k] * signal[k] for k in WEIGHTS), 1)


def _confidence(commits: int) -> str:
    return "high" if commits >= 20 else "medium" if commits >= 5 else "low"


def _area_reason(area: AreaStats) -> str:
    parts = [f"{len(area.files)} files; {area.total('bugfix')} bug-fix and {area.commits} total "
             f"commits in the window, {area.total('churn')} in the last 90 days",
             f"most-referenced file used by {area.fan_in} others"]  # fmt: skip
    if SENSITIVE.search(area.area):
        parts.append("sensitive name")
    if any(f.owned for f in area.files):
        parts.append("covered by CODEOWNERS")
    untested = sum(1 for f in area.files if not f.tested)
    if untested:
        parts.append(f"{untested} of {len(area.files)} files not named by any test")
    return "; ".join(parts)


def _file_reason(f: FileStats) -> str:
    parts = [f"{f.bugfix} bug-fix and {f.commits} total commits in the window, {f.churn} in "
             f"the last 90 days", f"used by {f.fan_in} other files"]  # fmt: skip
    parts += ["sensitive name"] if SENSITIVE.search(f.path) else []
    parts += ["covered by CODEOWNERS"] if f.owned else []
    parts += [] if f.tested else ["no test names it"]
    return "; ".join(parts)


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[(len(ordered) - 1) // 2] if ordered else 0.2


def propose(scan: Scan, default: float = 0.2, max_file_rules: int = 40) -> dict[str, Any]:
    """A proposed profile: each area gets the median of its files' scores; files that stand
    out from their area by 0.2 or more get their own rule (most different first)."""
    rules: list[dict[str, Any]] = []
    outliers: list[tuple[float, str, dict[str, Any]]] = []
    for area in scan.areas:
        scores = {f.path: file_score(f) for f in area.files}
        base = _median(list(scores.values()))
        pattern = "*" if area.area == "." else f"{area.area}/**"
        rules.append({"path": pattern, "score": base, "reason": _area_reason(area),
                      "confidence": _confidence(area.commits), "status": "proposed"})  # fmt: skip
        for f in area.files:
            if abs(scores[f.path] - base) >= 0.2 - 1e-9:
                outliers.append((abs(scores[f.path] - base), f.path, {
                    "path": f.path, "score": scores[f.path], "reason": _file_reason(f),
                    "confidence": _confidence(f.commits), "status": "proposed"}))  # fmt: skip
    outliers.sort(key=lambda o: (-o[0], o[1]))
    rules += [rule for _, _, rule in outliers[:max_file_rules]]
    return {"version": 1, "default": default, "proposed_from": scan.revision[:12],
            "window_days": scan.window_days, "rules": rules}  # fmt: skip


PROPOSAL_HEAD = (
    "# Proposed by `forge propose-profile`. Nothing uses this file until a person reviews\n"
    "# it: check every rule (start with confidence: low), adjust scores, then save it as\n"
    "# .forge/risk-profile.yaml on the default branch. See docs/risk-profile.md.\n"
)


def to_yaml(profile: dict[str, Any], head: str = PROPOSAL_HEAD) -> str:
    """A proposed profile as YAML, after a comment saying it needs review."""
    return head + yaml.safe_dump(profile, sort_keys=False, width=100)


def summary(scan: Scan, top: int = 15) -> list[dict[str, Any]]:
    """The riskiest-looking files: most bug fixes, then churn, then fan-in."""
    ranked = sorted(scan.files, key=lambda f: (-f.bugfix, -f.churn, -f.fan_in, f.path))[:top]
    return [{"path": f.path, "bugfix": f.bugfix, "churn_90d": f.churn, "commits": f.commits,
             "fan_in": f.fan_in, "tested": f.tested, "owned": f.owned} for f in ranked]  # fmt: skip
