"""Locked scoring specs: the single, unmodifiable definition of how each dimension scores.

Every dimension's formula, anchors, weights and gates live in ``spec/scoring/<id>.v<N>.md``:
YAML front matter that the engine reads, followed by the human explanation. Three locks
keep a spec from being changed by whoever is being scored:

1. **Hash pin.** Each dimension's code pins the SHA-256 of its spec file. If the bytes
   differ, the dimension refuses to score and the gate fails closed.
2. **Append-only.** ``forge spec verify`` fails any change that edits or deletes a spec
   file that already exists on the target branch. A formula change is a new file
   (``<id>.v2.md``) plus a code change to pin it, both behind code-owner review.
3. **Fingerprint.** Every verdict records the spec path, version and hash it used.
"""

from __future__ import annotations

import hashlib
import subprocess
from importlib import resources
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel

SPEC_PREFIX = "spec/"


class SpecError(RuntimeError):
    pass


class Spec(BaseModel):
    path: str  # e.g. scoring/complexity.v1.md
    sha256: str
    params: dict[str, Any]
    body: str

    @property
    def version(self) -> int:
        return int(self.params.get("version", 0))


def _source_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "spec"


def read_bytes(rel_path: str) -> bytes:
    packaged = resources.files("forge").joinpath("_spec", rel_path)
    if packaged.is_file():
        return packaged.read_bytes()
    path = _source_dir() / rel_path
    if not path.is_file():
        raise SpecError(f"spec file {rel_path} is missing")
    return path.read_bytes()


def sha256_of(rel_path: str) -> str:
    return hashlib.sha256(read_bytes(rel_path)).hexdigest()


def load(rel_path: str, expected_sha256: str) -> Spec:
    """Load a spec file, refusing it unless its bytes match the pinned hash."""
    raw = read_bytes(rel_path)
    digest = hashlib.sha256(raw).hexdigest()
    if digest != expected_sha256:
        raise SpecError(
            f"spec {rel_path} has sha256 {digest[:12]}, but the scorer pins "
            f"{expected_sha256[:12]}; the spec was modified"
        )
    text = raw.decode("utf-8")
    if not text.startswith("---\n"):
        raise SpecError(f"spec {rel_path} has no front matter")
    end = text.index("\n---\n", 4)
    params = yaml.safe_load(text[4:end]) or {}
    return Spec(path=rel_path, sha256=digest, params=params, body=text[end + 5 :])


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=False
    )


def _require_tree(repo: Path, rev: str, role: str) -> None:
    """Fail with an input error unless ``rev`` names a commit, tag or tree in ``repo``.

    Without this, a ``--head`` that doesn't resolve (a typo, a ref the CI job never
    fetched) makes every ``<head>:<path>`` lookup miss, so every locked spec reads as
    deleted and the gate trips as if someone had removed them.
    """
    found = _git(repo, "rev-parse", "--verify", "--quiet", f"{rev}^{{tree}}")
    if found.returncode != 0:
        raise SpecError(f"{role} revision {rev!r} does not resolve to a commit or tree in {repo}")


def verify_immutable(repo: Path, base: str, head: str) -> list[str]:
    """Return every spec file that exists at ``base`` and was edited or deleted at ``head``.

    Raises ``SpecError`` when ``base`` or ``head`` doesn't resolve, so a bad revision is an
    input error rather than a report that every spec was deleted.
    """
    _require_tree(repo, base, "base")
    _require_tree(repo, head, "head")
    listing = _git(repo, "ls-tree", "-r", "--format=%(objectname) %(path)", base, "--", "spec")
    if listing.returncode != 0:
        raise SpecError(f"cannot list spec files at {base}: {listing.stderr.strip()}")
    violations: list[str] = []
    # Judge the change against the commit it branched from, as a merge would: a spec that
    # ``base`` added after that commit isn't one the change deleted, and a spec ``base``
    # edited after it isn't one the change modified. Without a merge base, the tip decides.
    fork = _merge_base(repo, base, head)
    for line in listing.stdout.splitlines():
        blob, path = line.split(" ", 1)
        if not path.endswith(".md") or path == "spec/README.md":
            continue
        problem = _changed_by(repo, head, fork, path, blob)
        if problem:
            violations.append(f"{path} {problem}")
    return violations


def _changed_by(repo: Path, head: str, fork: str | None, path: str, tip: str) -> str | None:
    """How ``head`` changed a spec whose bytes on the target's tip are ``tip``, or None.

    Only a change relative to ``fork`` counts (the tip when there is no fork point), plus a
    copy of a spec the target added later that differs from the target's.
    """
    after = _blob(repo, head, path)
    if after == tip:
        return None
    before = _blob(repo, fork, path) if fork else tip
    if after is None:
        return "was deleted" if before is not None else None
    return "was modified" if after != before else None


def _merge_base(repo: Path, base: str, head: str) -> str | None:
    """The commit ``head`` branched from ``base`` at, or None (unrelated, a tree, shallow)."""
    found = _git(repo, "merge-base", base, head)
    if found.returncode != 0:
        return None
    return found.stdout.strip() or None


def _blob(repo: Path, rev: str, path: str) -> str | None:
    """The object id of ``path`` at ``rev``, or None if it isn't there."""
    found = _git(repo, "rev-parse", "--verify", "--quiet", f"{rev}:{path}")
    if found.returncode != 0:
        return None
    return found.stdout.strip() or None
