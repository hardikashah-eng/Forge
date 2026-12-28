"""Rebuild selected Repo2Bench tasks from local history, never from dataset scripts."""

import hashlib
import json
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


def prompt_audit(repo: Path, case: mine.Candidate) -> dict[str, str]:
    """Screen prompt for literal changed code/test lines without retaining those lines."""
    prompt = " ".join(case.message.split())
    diff = gitutil.run_git(
        repo,
        "diff",
        "--no-ext-diff",
        "--unified=0",
        case.parent,
        case.sha,
        "--",
        *[gitutil.literal_pathspec(path) for path in case.code + case.tests],
    )
    for line in diff.splitlines():
        if not line.startswith("+") or line.startswith("+++"):
            continue
        snippet = " ".join(line[1:].split())
        # Exact meaningful fragments only: heuristic, not a proof of no leakage.
        if len(snippet) >= 8 and len(snippet.split()) >= 2 and snippet in prompt:
            return {
                "prompt_sha256": hashlib.sha256(case.message.encode()).hexdigest(),
                "status": "requires-review",
            }
    return {
        "prompt_sha256": hashlib.sha256(case.message.encode()).hexdigest(),
        "status": "screened-no-literal-match",
    }


def require_reviewed_prompts(path: Path | None, audits: dict[str, dict[str, str]]) -> None:
    """Require an explicit reviewed hash for every task before paid execution."""
    expected = {sha: audit["prompt_sha256"] for sha, audit in audits.items()}
    if path is None:
        raise ValueError("provider execution requires --reviewed-prompts with exact prompt hashes")
    try:
        supplied = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise ValueError("invalid reviewed prompt hash file") from exc
    if supplied != expected:
        raise ValueError("reviewed prompt hashes do not match the prepared suite")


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
        elif prompt_audit(repo, case)["status"] == "requires-review":
            reason = "prompt may reveal reference or hidden test; revise before preparing suite"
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
