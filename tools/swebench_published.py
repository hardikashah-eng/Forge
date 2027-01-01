"""Gather SWE-bench Lite submissions' published patches for ``forge bench-published``.

Reads only public git repositories (no API, no paid calls):

1. each submission's ``all_preds.jsonl`` and ``_stats/resolved.json`` from
   ``github.com/SWE-bench-submissions/lite_<submission>``;
2. each task's base commit from the evaluation log of the first submission that has one
   (``git checkout <base> <test files>`` in ``test_output.txt``);
3. the base commit and the task's own pull request head (``refs/pull/<n>/head``), fetched at
   depth 1 into ``<work>/repos/<owner>__<name>``. The pull request head is the reference fix
   for the excess ratio; a pull request that later merged its target branch overstates it.

Usage:
    python tools/swebench_published.py <work> <submission>... [--repos owner/name ...]

Writes ``<work>/predictions/<submission>.jsonl`` (+ ``.resolved.json``) and
``<work>/tasks.json``; then run
``forge bench-published --tasks <work>/tasks.json --predictions <work>/predictions``.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

SUBMISSIONS = "https://github.com/SWE-bench-submissions/lite_{}"
_BASE = re.compile(r"git checkout ([0-9a-f]{40}) ")


def _git(*args: str, cwd: Path | None = None, check: bool = True) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                          check=check, timeout=1800).stdout  # fmt: skip


def submission(work: Path, name: str) -> Path:
    clone = work / "submissions" / name
    if not clone.exists():
        clone.parent.mkdir(parents=True, exist_ok=True)
        _git("clone", "-q", "--filter=blob:none", "--no-checkout", "--depth", "1",
             SUBMISSIONS.format(name), str(clone))  # fmt: skip
    out = work / "predictions"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.jsonl").write_text(_git("show", "HEAD:all_preds.jsonl", cwd=clone))
    resolved = _git("show", "HEAD:_stats/resolved.json", cwd=clone, check=False)
    (out / f"{name}.resolved.json").write_text(resolved or "[]")
    return clone


def base_commit(clones: list[Path], instance_id: str) -> str | None:
    for clone in clones:
        log = _git("show", f"HEAD:{instance_id}/test_output.txt", cwd=clone, check=False)
        found = _BASE.search(log)
        if found:
            return found.group(1)
    return None


def fetch(work: Path, instance_id: str, base: str) -> dict[str, str | None]:
    owner, rest = instance_id.split("__")
    name, number = rest.rsplit("-", 1)
    repo = work / "repos" / f"{owner}__{name}"
    if not repo.exists():
        _git("init", "-q", str(repo))
        _git("remote", "add", "origin", f"https://github.com/{owner}/{name}.git", cwd=repo)
    _git("fetch", "-q", "--depth", "1", "--no-tags", "origin", base, cwd=repo)
    ref = f"refs/swe/pr-{number}"
    _git("fetch", "-q", "--depth", "1", "--no-tags", "origin",
         f"+refs/pull/{number}/head:{ref}", cwd=repo, check=False)  # fmt: skip
    reference = _git("rev-parse", "-q", "--verify", ref, cwd=repo, check=False).strip()
    return {"repo": str(repo), "base": base, "reference": reference or None}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("work", type=Path)
    parser.add_argument("submissions", nargs="+")
    parser.add_argument("--repos", nargs="*", help="only these owner/name repositories")
    args = parser.parse_args()
    clones = [submission(args.work, s) for s in args.submissions]
    ids = sorted({json.loads(x)["instance_id"]
                  for s in args.submissions
                  for x in (args.work / "predictions" / f"{s}.jsonl").read_text().splitlines()
                  if x.strip()})  # fmt: skip
    if args.repos:
        wanted = {r.replace("/", "__") for r in args.repos}
        ids = [i for i in ids if i.rsplit("-", 1)[0] in wanted]
    tasks = {}
    for instance_id in ids:
        base = base_commit(clones, instance_id)
        if base:
            tasks[instance_id] = fetch(args.work, instance_id, base)
        else:
            print(f"skipped {instance_id}: no base commit in any evaluation log")
    (args.work / "tasks.json").write_text(json.dumps(tasks, indent=1, sort_keys=True) + "\n")
    print(f"{len(tasks)} tasks, {len(args.submissions)} submissions -> {args.work}")


if __name__ == "__main__":
    main()
