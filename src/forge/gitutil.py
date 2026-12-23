"""Read-only git helpers: resolve revisions, list changed files and export trees."""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from os.path import realpath
from pathlib import Path


class GitError(RuntimeError):
    pass


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {proc.stderr.strip()}")
    return proc.stdout


def resolve(repo: Path, rev: str) -> str:
    return _git(repo, "rev-parse", "--verify", f"{rev}^{{commit}}").strip()


def merge_base(repo: Path, base: str, head: str) -> str:
    return _git(repo, "merge-base", base, head).strip()


def changed_files(repo: Path, base: str, head: str) -> list[str]:
    """Files added, copied, modified, renamed or type-changed between base and head."""
    out = _git(repo, "diff", "--name-only", "--no-renames", "--diff-filter=ACMRT", base, head)
    return sorted(line for line in out.splitlines() if line)


def deleted_files(repo: Path, base: str, head: str) -> list[str]:
    out = _git(repo, "diff", "--name-only", "--no-renames", "--diff-filter=D", base, head)
    return sorted(line for line in out.splitlines() if line)


def exists_at(repo: Path, rev: str, path: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "-e", f"{rev}:{path}"],
        capture_output=True,
        check=False,
    )
    return proc.returncode == 0


def export_tree(repo: Path, rev: str, dest: Path) -> Path:
    """Write the full tree at ``rev`` into ``dest`` (no .git), byte for byte as committed.

    The files come from git's objects, not ``git archive``: archive obeys the tree's own
    ``.gitattributes``, where ``export-ignore`` leaves a file out and ``export-subst``
    rewrites it, so one line there hid a file from every check. A symlink that points
    outside ``dest`` is written as a plain file holding its target text (see ``_make_links``).
    """
    dest.mkdir(parents=True, exist_ok=True)
    links: list[tuple[Path, str]] = []
    for mode, rel, data in _tree_files(repo, rev, dest.with_suffix(".oids")):
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if mode == "120000":
            links.append((target, data.decode("utf-8", "surrogateescape")))
        elif mode == "160000":
            target.mkdir(exist_ok=True)  # a submodule: an empty folder, as archive wrote it
        else:
            target.write_bytes(data)
            target.chmod(0o755 if mode == "100755" else 0o644)
    _make_links(dest, links)
    return dest


def _tree_files(repo: Path, rev: str, oids: Path) -> Iterator[tuple[str, str, bytes]]:
    """(mode, path, contents) of every entry at ``rev``; a submodule's contents are empty."""
    proc = subprocess.run(["git", "-C", str(repo), "ls-tree", "-r", "-z", "--full-tree", rev],
                          capture_output=True, check=False)  # fmt: skip
    if proc.returncode != 0:
        raise GitError(f"git ls-tree {rev}: {proc.stderr.decode(errors='replace').strip()}")
    entries: list[tuple[str, str, str, str]] = []
    for record in filter(None, proc.stdout.split(b"\0")):
        meta, _, raw = record.partition(b"\t")
        mode, kind, oid = meta.decode("ascii").split(" ")
        path = raw.decode("utf-8", "surrogateescape")
        if path.startswith("/") or {"", ".", ".."} & set(path.split("/")):
            raise GitError(f"refusing to export {path!r} from {rev}: not a path inside the tree")
        entries.append((mode, kind, oid, path))
    blobs = _blobs(repo, [oid for _, kind, oid, _ in entries if kind == "blob"], oids)
    for mode, kind, _, path in entries:
        yield mode, path, next(blobs) if kind == "blob" else b""


def _blobs(repo: Path, wanted: list[str], oids: Path) -> Iterator[bytes]:
    """The contents of each blob in ``wanted``, in order, from one ``git cat-file`` process."""
    oids.write_text("".join(f"{oid}\n" for oid in wanted), encoding="ascii")
    try:
        with oids.open("rb") as stdin, subprocess.Popen(
            ["git", "-C", str(repo), "cat-file", "--batch"],
            stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ) as proc:  # fmt: skip
            out = proc.stdout
            if out is None:  # only for the type checker: stdout is a pipe
                raise GitError("git cat-file: no output")
            for oid in wanted:
                header = out.readline().split()
                if len(header) != 3 or header[1] != b"blob":
                    raise GitError(f"git cat-file: blob {oid} is missing")
                data = out.read(int(header[2]))
                out.read(1)  # the newline after each object
                yield data
    finally:
        oids.unlink(missing_ok=True)


def _make_links(dest: Path, links: list[tuple[Path, str]]) -> None:
    """Make the tree's symlinks; any that leads outside ``dest`` becomes a plain file.

    A link to an absolute path, or one that resolves outside the tree (through other links
    too), is written as a regular file holding its target text, as git checks links out
    with ``core.symlinks=false``, so no link in ``dest`` escapes it. Checked once every
    link exists, and again after each pass of replacements, so a chain can't slip past.
    """
    for link, target in links:
        link.symlink_to(target)
    root = realpath(dest)
    pending = links
    while escaping := [(link, t) for link, t in pending if _escapes(root, link, t)]:
        for link, target in escaping:
            link.unlink()
            link.write_bytes(target.encode("utf-8", "surrogateescape"))
            link.chmod(0o644)
        pending = [entry for entry in pending if entry not in escaping]


def _escapes(root: str, link: Path, target: str) -> bool:
    """True when ``link`` (to ``target``) is absolute or resolves outside ``root``."""
    resolved = realpath(link)
    return target.startswith("/") or not (resolved == root or resolved.startswith(root + "/"))


def run_git(repo: Path, *args: str) -> str:
    """Run a git command in ``repo`` and return its stdout (raises GitError on failure)."""
    return _git(repo, *args)
