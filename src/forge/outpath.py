"""Where an MCP tool writes the file it was asked to write.

The MCP server is long-lived and its working directory is wherever the agent's host
started it (often not the repo, sometimes ``/``). A relative ``out_path`` taken against
that directory lands somewhere the agent never looks, or fails after the whole test run.
Tools that take a ``repo_path`` therefore read a relative ``out_path`` from the repo, and
return the absolute path they wrote, so the agent can pass it back as-is.
"""

from __future__ import annotations

from pathlib import Path


def resolve(repo_path: str, out_path: str) -> Path:
    """``out_path`` as an absolute path: relative ones are taken from ``repo_path``.

    An absolute path (or one starting with ``~``) is used as given. A relative path that
    climbs out of the repo with ``..`` is allowed too: the caller could name the same
    place with an absolute path, so refusing it would protect nothing.
    """
    path = Path(out_path).expanduser()
    if path.is_absolute():
        return path
    return Path(repo_path).expanduser().resolve() / path
