"""The scoring context: every revision, tree and rule a dimension may look at.

Opened once per scoring run and shared by all dimensions, so each tree is exported once
and every dimension sees exactly the same inputs.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from forge import gitdiff, gitutil, globs
from forge import policy as policy_mod
from forge import standards as std_mod
from forge.configerror import reading as reading_config
from forge.policy import Policy
from forge.standards import Standards
from forge.testrun import Evidence

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class Context:
    repo: Path
    target_sha: str  # target branch tip as given
    compare_sha: str  # what findings are diffed against (merge base by default)
    head_sha: str
    policy_sha: str  # trusted revision supplying .forge/ policy and standards
    base_tree: Path
    head_tree: Path
    policy_tree: Path
    work: Path
    policy: Policy
    policy_source: str | None
    standards: dict[str, Standards]
    standards_sources: dict[str, dict[str, str]]
    changed: list[str]
    deleted: list[str]
    allow_exec: bool = False  # may run code from the trees (sandbox jobs only)
    test_evidence: Evidence | None = None  # from `forge tests run`, if the gate supplied it
    _hunks: dict[str, tuple[set[int], set[int]]] = field(default_factory=dict)
    # per-run caches for helpers that measure a whole tree once (forge.callgraph)
    cache: dict[str, Any] = field(default_factory=dict)

    def language_of(self, path: str) -> str | None:
        for language in sorted(self.standards):
            if self.standards[language].covers(path):
                return language
        return None

    def changed_in(self, language: str) -> list[str]:
        return [p for p in self.changed if self.language_of(p) == language]

    def deleted_in(self, language: str) -> list[str]:
        return [p for p in self.deleted if self.language_of(p) == language]

    def is_test(self, path: str, language: str = "python") -> bool:
        std = self.standards.get(language)
        if std is None or not std.tests.paths:
            return False
        return globs.match_any(path, std.tests.paths)

    def line_changes(self, path: str) -> tuple[set[int], set[int]]:
        """(lines added or modified in head, lines removed or modified in base) for a file."""
        path = gitutil.literal_pathspec(path)  # this file only, never a pattern; also the key
        if path not in self._hunks:
            out = gitdiff.patch(
                self.repo, "--no-renames", "-U0", self.compare_sha, self.head_sha, "--", path
            )
            added: set[int] = set()
            removed: set[int] = set()
            for line in out.splitlines():
                match = _HUNK.match(line)
                if not match:
                    continue
                old_start, old_len = int(match[1]), int(match[2] or "1")
                new_start, new_len = int(match[3]), int(match[4] or "1")
                removed.update(range(old_start, old_start + old_len))
                added.update(range(new_start, new_start + new_len))
            self._hunks[path] = (added, removed)
        return self._hunks[path]

    def git(self, *args: str) -> str:
        """Run a read-only git command in the repository and return its output.

        Read as UTF-8 whatever the locale, with undecodable bytes replaced: an old commit
        message or a Latin-1 source file in a diff must not stop the whole scoring run.
        """
        return subprocess.run(
            ["git", "-C", str(self.repo), *args],
            capture_output=True, encoding="utf-8", errors="replace", check=True,
        ).stdout  # fmt: skip

    def trailers(self, key: str) -> list[str]:
        """Values of a git trailer (e.g. ``Forge-Scope``) in the PR's commit messages.

        Only real trailers count: ``Key: value`` lines in the last paragraph of a message,
        as git itself parses them, so a sentence that happens to start with the key
        doesn't declare anything. A value folded over several lines is unfolded to one
        line, as ``git interpret-trailers`` reads it, so it can't break a report table.
        """
        out = self.git(
            "log", f"--format=%(trailers:key={key},valueonly,unfold,separator=%x00)%x1e",
            f"{self.compare_sha}..{self.head_sha}",
        )  # fmt: skip
        values = [v.strip() for chunk in out.split("\x1e") for v in chunk.split("\x00")]
        return [v for v in values if v]

    def exists_in_base(self, path: str) -> bool:
        return (self.base_tree / path).is_file()

    def read(self, which: str, path: str) -> str | None:
        tree = self.base_tree if which == "base" else self.head_tree
        try:
            return (tree / path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None


@contextmanager
def open_context(
    repo: Path,
    base: str,
    head: str = "HEAD",
    policy_ref: str | None = None,
    review_below: int | None = None,
    use_merge_base: bool = True,
    allow_exec: bool = False,
    test_evidence: Evidence | None = None,
) -> Iterator[Context]:
    """Export base, head and policy trees and load the trusted policy and standards.

    ``policy_ref`` defaults to ``base`` as given (the target branch tip), never the PR.
    """
    repo = repo.resolve()
    head_sha = gitutil.resolve(repo, head)
    target_sha = gitutil.resolve(repo, base)
    policy_sha = gitutil.resolve(repo, policy_ref) if policy_ref else target_sha
    compare_sha = gitutil.merge_base(repo, target_sha, head_sha) if use_merge_base else target_sha

    with tempfile.TemporaryDirectory(prefix="forge-") as tmp:
        tmp_path = Path(tmp)
        head_tree = gitutil.export_tree(repo, head_sha, tmp_path / "head")
        base_tree = gitutil.export_tree(repo, compare_sha, tmp_path / "base")
        policy_tree = (
            base_tree
            if policy_sha == compare_sha
            else gitutil.export_tree(repo, policy_sha, tmp_path / "policy")
        )
        with reading_config(".forge/policy.yaml", policy_sha):
            loaded_policy = policy_mod.load(policy_tree)
        policy = loaded_policy.policy
        if review_below is not None:
            gate_rules = policy.gate.model_copy(update={"review_below": review_below})
            policy = policy.model_copy(update={"gate": gate_rules})
        standards: dict[str, Standards] = {}
        sources: dict[str, dict[str, str]] = {}
        for language in std_mod.available_languages():
            with reading_config(f".forge/standards/{language}.yaml", policy_sha):
                loaded = std_mod.load(language, policy_tree)
            standards[language] = loaded.standards
            sources[language] = loaded.sources
        yield Context(
            repo=repo,
            target_sha=target_sha,
            compare_sha=compare_sha,
            head_sha=head_sha,
            policy_sha=policy_sha,
            base_tree=base_tree,
            head_tree=head_tree,
            policy_tree=policy_tree,
            work=tmp_path / "work",
            policy=policy,
            policy_source=loaded_policy.source,
            standards=standards,
            standards_sources=sources,
            changed=gitutil.changed_files(repo, compare_sha, head_sha),
            deleted=gitutil.deleted_files(repo, compare_sha, head_sha),
            allow_exec=allow_exec,
            test_evidence=test_evidence,
        )
