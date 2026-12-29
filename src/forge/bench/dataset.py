"""Rebuild selected Repo2Bench tasks from local history, never from dataset scripts."""

import tomllib
from collections.abc import Callable
from pathlib import Path

from forge import gitutil
from forge import suite_mine as mine


def selections(dataset: Path) -> dict[str, tuple[str, str]]:
    selected = {}
    for metadata in sorted(dataset.glob("*/task.toml")):
        row = tomllib.loads(metadata.read_text())["metadata"]
        sha = row["commit_sha"]
        prompt = metadata.with_name("instruction.md").read_text().strip()
        if sha in selected or not prompt:
            raise ValueError(f"duplicate or empty task: {metadata}")
        selected[sha] = (row["parent_sha"], prompt)
    if not selected:
        raise ValueError("expected a Repo2Bench directory containing */task.toml")
    return selected


def discover(
    repo: Path,
    head: str,
    limit: int,
    check: Callable[[str, Path], int],
    dataset: Path | None = None,
) -> mine.Mined:
    requested = selections(dataset) if dataset else None
    result = mine.Mined()
    for case in mine.candidates(repo, head, mine.DEFAULT_TESTS):
        case.code.extend(gitutil.deleted_files(repo, case.parent, case.sha))
        if requested is not None:
            if case.sha not in requested:
                continue
            parent, case.message = requested.pop(case.sha)
            if parent != case.parent:
                raise ValueError(f"wrong parent for {case.sha}")
        result.scanned += 1
        reason = None
        if len(result.cases) >= limit:
            reason = "task limit reached"
        elif not case.code or not case.tests:
            reason = "requires both code and tests"
        elif len(case.tests) > 20 or any(not t.endswith(".py") for t in case.tests):
            reason = "requires at most 20 Python tests"
        elif any(
            line.startswith(("120000 ", "160000 "))
            for ref in (case.parent, case.sha)
            for line in gitutil.run_git(repo, "ls-tree", "-r", ref).splitlines()
        ):
            reason = "links and submodules require a custom suite"
        else:
            command = mine.command_for(mine.DEFAULT_COMMAND, case.tests)
            reason = mine.check(repo, case, command, check)
        if reason:
            result.rejected.append(mine.Rejected(sha=case.sha, pr=case.pr, reason=reason))
        else:
            result.cases.append(case)
    if requested:
        raise ValueError(f"tasks absent from local first-parent history: {sorted(requested)}")
    return result


def coverage(repo: Path, head: str, mined: mine.Mined) -> dict[str, dict[str, float]]:
    """Compare subsystem presence in the requested history with retained cases."""
    accepted = {case.sha for case in mined.cases}
    scope = accepted | {item.sha for item in mined.rejected}
    counts: dict[str, dict[str, float]] = {}
    for case in mine.candidates(repo, head, mine.DEFAULT_TESTS):
        if case.sha not in scope:
            continue
        paths = case.code + case.tests + gitutil.deleted_files(repo, case.parent, case.sha)
        areas = {p.split("/")[0] if "/" in p else "(root)" for p in paths}
        for area in areas or {"(other)"}:
            entry = counts.setdefault(area, {"history": 0, "tasks": 0})
            entry["history"] += 1
            entry["tasks"] += int(case.sha in accepted)
    for entry in counts.values():
        entry["history_share"] = entry["history"] / max(1, mined.scanned)
        entry["task_share"] = entry["tasks"] / max(1, len(accepted))
    return counts
