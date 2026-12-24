"""Risk-profile drift: where the reviewed profile no longer matches the repository.

``detect`` compares the reviewed ``.forge/risk-profile.yaml`` with a fresh
``profiling.propose`` at the same revision, and with the outcome ledger since the profile
was last changed. It reports four kinds of finding:

- **hot spot**: the history now scores an area or file at least ``threshold`` above what the
  profile gives it;
- **reverted**: a PR merged since the profile changed was reverted or regression-linked, and
  it touched files the profile rates below ``REVERT_FLOOR``;
- **cooled**: the history scores it at least ``threshold`` below the profile. Reported only;
  history can't see why someone rated code as critical, so drift never proposes lowering;
- **stale**: a rule that matches no file any more. Every tracked file counts, not only the
  code files the draft scores: Risk applies the profile to schema, CI and build files too
  (``.sql``, ``.proto``, ``migrations/``, ``.github/``), so a rule for them is live.

The result is a *proposal*: the live profile with hot spots and reverted files raised and
stale rules marked, every change ``status: proposed`` with its evidence. Like
``propose-profile`` it never writes the live profile; a person reviews it in a PR.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel

from forge import gitutil, globs, outcomes, profiling
from forge.custom_dimensions import DEFAULT_CRITICALITY, criticality

LIVE = Path(".forge/risk-profile.yaml")
REVERT_FLOOR = 0.5
HEAD = ("# Proposed by `forge detect-drift`: the reviewed profile with drift applied. Rules\n"
        "# marked `status: proposed` changed; `was` is the reviewed score. Review them,\n"
        "# remove `status`, `was` and `drift`; save it as the live profile.\n")  # fmt: skip
Kind = Literal["hot spot", "reverted", "cooled", "stale"]


class Finding(BaseModel):
    """One place where the reviewed profile and the history disagree."""

    kind: Kind
    path: str  # a rule pattern or a file
    live: float | None
    proposed: float | None  # None: report only
    reason: str


class Drift(BaseModel):
    """Every finding at one revision, and the proposed profile with them applied."""

    revision: str
    since: int  # commit time the profile was last changed (0: never committed)
    threshold: float
    findings: list[Finding]
    profile: dict[str, Any]  # the proposal


def _load_live(repo: Path, rev: str) -> dict[str, Any] | None:
    """The reviewed profile as committed at ``rev`` (not the working tree)."""
    try:
        text = gitutil.run_git(repo, "show", f"{rev}:{LIVE.as_posix()}")
    except gitutil.GitError:
        return None
    data = yaml.safe_load(text) or {}
    return data if isinstance(data, dict) else None


def _changed_at(repo: Path, rev: str) -> int:
    out = gitutil.run_git(repo, "log", "-1", "--format=%ct", rev, "--", LIVE.as_posix())
    return int(out.strip() or 0)


def _covered(pattern: str, files: list[str]) -> list[str]:
    return [f for f in files if globs.match(f, pattern)]


def _live_score(live: dict[str, Any], pattern: str, files: list[str]) -> float:
    """What the profile gives a fresh rule: its own rule if it has one, else the median of
    what it gives the files the rule covers."""
    for rule in live.get("rules") or []:
        if rule.get("path") == pattern:
            return float(rule.get("score", DEFAULT_CRITICALITY))
    scores = sorted(criticality(live, f) for f in _covered(pattern, files) or [pattern])
    return scores[(len(scores) - 1) // 2]


def _compare(live: dict[str, Any], fresh: dict[str, Any], files: list[str],
             threshold: float) -> list[Finding]:  # fmt: skip
    findings = []
    for rule in fresh["rules"]:
        now, was = float(rule["score"]), _live_score(live, rule["path"], files)
        if now - was >= threshold - 1e-9:
            findings.append(Finding(kind="hot spot", path=rule["path"], live=was, proposed=now,
                                    reason=rule["reason"]))  # fmt: skip
        elif was - now >= threshold - 1e-9:
            findings.append(Finding(kind="cooled", path=rule["path"], live=was, proposed=None,
                                    reason=rule["reason"]))  # fmt: skip
    return findings


def _touched(repo: Path, sha: str) -> list[str]:
    try:
        return gitutil.changed_files(repo, f"{sha}^1", sha)
    except gitutil.GitError:  # the root commit
        return []


def _reverted(repo: Path, rev: str, live: dict[str, Any], since: int,
              files: set[str]) -> list[Finding]:  # fmt: skip
    """Files the profile rates low that PRs merged since ``since`` broke."""
    hits: dict[str, list[str]] = {}
    for o in outcomes.label(repo, rev, szz=False):
        bad = [lb for lb in o.labels if lb.level in ("L1", "L2")]
        if o.merged_at <= since or not bad:
            continue
        for path in _touched(repo, o.sha):
            if path in files and criticality(live, path) < REVERT_FLOOR:
                hits.setdefault(path, []).append(f"{o.pr or o.sha[:12]} {bad[0].kind} by "
                                                 f"{bad[0].by_title!r}")  # fmt: skip
    return [Finding(kind="reverted", path=p, live=criticality(live, p),
                    proposed=min(1.0, round(criticality(live, p) + 0.2, 1)),
                    reason="; ".join(why)) for p, why in sorted(hits.items())]  # fmt: skip


def _tracked(repo: Path, rev: str) -> list[str]:
    """Every file in the tree at ``rev``, as git stores its name (NUL-separated, unquoted)."""
    listing = gitutil.run_git(repo, "ls-tree", "-r", "-z", "--name-only", rev)
    return [p for p in listing.split("\0") if p]


def _stale(live: dict[str, Any], files: list[str]) -> list[Finding]:
    """Rules that match none of ``files`` (every tracked file at the revision)."""
    rules = [r for r in live.get("rules") or [] if not _covered(str(r.get("path")), files)]
    return [Finding(kind="stale", path=str(r.get("path")), live=float(r.get("score", 0)),
                    proposed=None, reason="matches no file at this revision")
            for r in rules]  # fmt: skip


def _apply(live: dict[str, Any], findings: list[Finding], rev: str,
           files: list[str] | None = None) -> dict[str, Any]:  # fmt: skip
    """The live profile with raises applied and stale rules marked, each as proposed. A rule
    drift adds is pinned around for any of ``files`` it would otherwise lower."""
    proposal = copy.deepcopy(live)
    rules: list[dict[str, Any]] = proposal.setdefault("rules", [])
    by_path = {r.get("path"): r for r in rules}
    added: list[str] = []
    for f in findings:
        if f.kind == "stale" and f.path in by_path:
            by_path[f.path].update(status="proposed: remove", drift=f.reason)
        if f.proposed is None:
            continue
        rule = by_path.get(f.path)
        if rule is None:
            rule = by_path[f.path] = {"path": f.path}
            rules.append(rule)
            added.append(f.path)
        rule.update(score=max(f.proposed, float(rule.get("score", 0))), status="proposed",
                    was=f.live, drift=f"{f.kind}: {f.reason}")  # fmt: skip
    _keep_reviewed(live, proposal, by_path, added, files or [])
    proposal["drift_from"] = rev[:12]
    return proposal


def _keep_reviewed(live: dict[str, Any], proposal: dict[str, Any],
                   by_path: dict[Any, dict[str, Any]], added: list[str],
                   files: list[str]) -> None:  # fmt: skip
    """Pin each file a rule in ``added`` would lower to its reviewed score.

    The longest matching pattern wins, so a new area rule (``src/api/**``) outranks a shorter
    reviewed one (``**/auth*``) for every file both match, lowering those the reviewer rated
    higher. An exact-path rule is longer than the area rule (or level with it and ahead of
    it), so it keeps the reviewed score.
    """
    for path in sorted({f for f in files if any(globs.match(f, p) for p in added)}):
        was = criticality(live, path)
        if criticality(proposal, path) >= was - 1e-9:
            continue
        by = max((p for p in added if globs.match(path, p)), key=len)
        rule = by_path.get(path)
        if rule is None:  # ahead of the new rule: on equal length the first rule wins
            rule = by_path[path] = {"path": path}
            proposal["rules"].insert(proposal["rules"].index(by_path[by]), rule)
        rule.update(score=max(was, float(rule.get("score", 0))), status="proposed", was=was,
                    drift=f"kept at the reviewed score: `{by}` would lower it")  # fmt: skip


def _tree_files(repo: Path, rev: str) -> list[str]:
    """Every file at ``rev``: the profile scores schema, CI and build files too."""
    listing = gitutil.run_git(repo, "ls-tree", "-r", "-z", "--name-only", rev)
    return [p for p in listing.split("\0") if p]


def detect(repo: Path, rev: str = "HEAD", window_days: int = 365, depth: int = 2,
           threshold: float = 0.2, since: int | None = None) -> Drift | None:  # fmt: skip
    """None when the revision has no reviewed profile (run propose-profile first)."""
    live = _load_live(repo, rev)
    if live is None:
        return None
    scan = profiling.scan(repo, rev, window_days, depth)
    files = [f.path for f in scan.files]
    since = _changed_at(repo, rev) if since is None else since
    findings = (_compare(live, profiling.propose(scan), files, threshold)
                + _reverted(repo, rev, live, since, set(files))
                + _stale(live, _tracked(repo, scan.revision)))  # fmt: skip
    return Drift(revision=scan.revision, since=since, threshold=threshold, findings=findings,
                 profile=_apply(live, findings, scan.revision,
                                _tree_files(repo, scan.revision)))  # fmt: skip


def markdown(drift: Drift) -> str:
    """The findings as a table, or one line saying there are none."""
    if not drift.findings:
        return f"No drift at `{drift.revision[:12]}`: the reviewed profile still fits.\n"
    lines = [f"### Risk-profile drift at `{drift.revision[:12]}`", "",
             "| Kind | Path | Profile | Proposed | Evidence |",
             "|---|---|---|---|---|"]  # fmt: skip
    for f in drift.findings:
        proposed = "report only" if f.proposed is None else f"{f.proposed:.1f}"
        live = "–" if f.live is None else f"{f.live:.1f}"
        lines.append(f"| {f.kind} | `{f.path}` | {live} | {proposed} | {f.reason} |")
    return "\n".join(lines) + "\n"
