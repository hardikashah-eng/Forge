"""Baseline Forge on a real project's merged PRs, and prove the ranking is reproducible.

For each of the last N first-parent commits on the default branch (each one a merged PR
in squash- or merge-commit workflows), Forge scores ``commit^1 -> commit`` ``runs`` times.
Every run of the same PR must produce the same fingerprint, and the ranking of PRs must be
identical across runs. Results are written as CSV and Markdown.
"""

from __future__ import annotations

import csv
import re
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from pydantic import BaseModel

from forge import compliance, gitpaths

_PR_NUMBER = re.compile(r"(?:#|pull request #)(\d+)")


class PrResult(BaseModel):
    project: str
    commit: str
    pr: str
    title: str
    files_changed: int
    lines_changed: int
    score: int | None
    gate: str
    defects: int
    hygiene: int
    cosmetic: int
    top_codes: str
    incomplete: int
    fingerprints: list[str]

    @property
    def reproducible(self) -> bool:
        return len(set(self.fingerprints)) == 1


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout


def _clone(url: str, dest: Path, depth: int) -> Path:
    subprocess.run(
        ["git", "clone", "--quiet", "--single-branch", f"--depth={depth}", url, str(dest)],
        check=True,
        capture_output=True,
    )
    return dest


def _diff_size(repo: Path, base: str, head: str) -> tuple[int, int]:
    files = lines = 0
    for row in _git(repo, "diff", "--numstat", base, head).splitlines():
        added, removed, _ = row.split("\t", 2)
        files += 1
        if added != "-":
            lines += int(added) + int(removed)
    return files, lines


_CODE = (".py",)


def _changes_code(repo: Path, parent: str, sha: str) -> bool:
    """Whether the commit changes a code file (``-z``: paths as on disk, not C-quoted)."""
    changed = gitpaths.split_paths(_git(repo, "diff", "-z", "--name-only", parent, sha))
    return any(path.endswith(_CODE) for path in changed)


def score_project(url: str, count: int, runs: int, work: Path) -> list[PrResult]:
    """Score the last ``count`` merged PRs that change code (docs-only and CI-only PRs are
    skipped, since there is nothing to rank them on)."""
    name = url.rstrip("/").removesuffix(".git").split("github.com/")[-1]
    scan = count * 8
    repo = _clone(url, work / name.replace("/", "__"), depth=scan + 2)
    commits = _git(repo, "log", "--first-parent", f"-n{scan}", "--format=%H%x09%s").splitlines()
    results: list[PrResult] = []
    for line in commits:
        if len(results) >= count:
            break
        sha, subject = line.split("\t", 1)
        try:
            parent = _git(repo, "rev-parse", f"{sha}^1").strip()
        except subprocess.CalledProcessError:
            continue  # reached the shallow boundary
        if not _changes_code(repo, parent, sha):
            continue
        verdicts = [compliance.check(repo, parent, sha, use_merge_base=False) for _ in range(runs)]
        first = verdicts[0]
        codes = Counter(s.finding.code for lang in first.languages for s in lang.new).most_common(3)
        files, lines = _diff_size(repo, parent, sha)
        pr = _PR_NUMBER.search(subject)
        results.append(
            PrResult(
                project=name,
                commit=sha[:12],
                pr=f"#{pr.group(1)}" if pr else "",
                title=subject[:80],
                files_changed=files,
                lines_changed=lines,
                score=first.score,
                gate=first.gate,
                defects=sum(lang.tiers.defect for lang in first.languages),
                hygiene=sum(lang.tiers.hygiene for lang in first.languages),
                cosmetic=sum(lang.tiers.cosmetic for lang in first.languages),
                top_codes=", ".join(f"{c}×{n}" for c, n in codes),
                incomplete=len(first.incomplete_evidence),
                fingerprints=[v.fingerprint for v in verdicts],
            )
        )
    return results


def ranking(results: list[PrResult]) -> list[str]:
    """Deterministic order: best score first; unscored last; ties broken by commit."""
    return [
        r.commit
        for r in sorted(results, key=lambda r: (r.score is None, -(r.score or 0), r.commit))
    ]


def _spearman(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3:
        return None

    def ranks(values: list[float]) -> list[float]:
        order = sorted(range(n), key=lambda i: values[i])
        out = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and values[order[j + 1]] == values[order[i]]:
                j += 1
            for k in range(i, j + 1):
                out[order[k]] = (i + j) / 2
            i = j + 1
        return out

    rx, ry = ranks(xs), ranks(ys)
    mx, my = sum(rx) / n, sum(ry) / n
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=True))
    vx = sum((a - mx) ** 2 for a in rx) ** 0.5
    vy = sum((b - my) ** 2 for b in ry) ** 0.5
    return None if vx == 0 or vy == 0 else cov / (vx * vy)


def write_report(results: list[PrResult], runs: int, out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    with (out / "baseline.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        fields = [f for f in PrResult.model_fields if f != "fingerprints"]
        writer.writerow([*fields, "reproducible"])
        for r in results:
            writer.writerow([*(getattr(r, f) for f in fields), r.reproducible])

    lines = [
        "# Forge baseline on merged PRs",
        "",
        f"Each PR was scored **{runs} times**. A PR is reproducible when every run gives the "
        "same fingerprint; the ranking is stable when it is identical across runs.",
        "",
        "| Project | PRs | Reproducible | Pass | Review | Block | Median score | ρ(score, lines) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for project in sorted({r.project for r in results}):
        rows = [r for r in results if r.project == project]
        scored = sorted(r.score for r in rows if r.score is not None)
        median = scored[len(scored) // 2] if scored else None
        pairs = [(r.score, r.lines_changed) for r in rows if r.score is not None]
        rho = _spearman([float(s) for s, _ in pairs], [float(n) for _, n in pairs])
        gates = Counter(r.gate for r in rows)
        lines.append(
            f"| {project} | {len(rows)} | {sum(r.reproducible for r in rows)}/{len(rows)} "
            f"| {gates['pass']} | {gates['review']} | {gates['block']} "
            f"| {'—' if median is None else median} "
            f"| {'—' if rho is None else f'{rho:+.2f}'} |"
        )
    lines += [
        "",
        "## Every PR, ranked within its project",
        "",
        "| Project | Rank | PR | Score | Gate | Defects | Hygiene | Cosmetic | "
        "Top finding codes | Lines | Title |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for project in sorted({r.project for r in results}):
        by_commit = {r.commit: r for r in results if r.project == project}
        for rank, commit in enumerate(ranking(list(by_commit.values())), start=1):
            r = by_commit[commit]
            title = r.title.replace("|", "\\|")
            lines.append(
                f"| {project} | {rank} | {r.pr or r.commit} "
                f"| {'n/a' if r.score is None else r.score} | {r.gate} | −{r.defects} "
                f"| −{r.hygiene} | −{r.cosmetic} | {r.top_codes or '—'} "
                f"| {r.lines_changed} | {title} |"
            )
    path = out / "baseline.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def run(urls: list[str], count: int, runs: int, out: Path) -> tuple[list[PrResult], Path]:
    with tempfile.TemporaryDirectory(prefix="forge-baseline-") as tmp:
        results = [r for url in urls for r in score_project(url, count, runs, Path(tmp))]
    return results, write_report(results, runs, out)
