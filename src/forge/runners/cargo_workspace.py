"""Where cargo runs for a changed crate, and which directory its diagnostics are relative to.

Cargo runs rustc from the workspace root, so in a workspace the ``file_name`` of every
JSON diagnostic is relative to the root, not to the member crate being checked. Reading
it against the member doubles the member's directory (``crates/a/crates/a/src/lib.rs``),
and a member that another changed member depends on is reported once per dependent.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from forge.runners.common import run


def _workspace_root(cargo: str, crate: Path, work: Path) -> Path:
    """The root of the workspace ``crate`` belongs to: ``crate`` itself when it has none.

    Cargo runs rustc from the workspace root, so the file names in its JSON diagnostics are
    relative to that directory, not to the member crate that was checked. If cargo can't
    say (a broken manifest), the crate is used and the clippy run reports the error.
    """
    try:
        proc = run(
            [cargo, "locate-project", "--workspace", "--message-format", "plain"],
            crate, work, timeout=120,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return crate
    manifest = Path(proc.stdout.strip())
    if proc.returncode != 0 or not manifest.is_absolute() or manifest.name != "Cargo.toml":
        return crate
    return manifest.parent


def clippy_targets(cargo: str, crates: list[Path], work: Path) -> list[tuple[Path, Path]]:
    """(workspace root, crate manifest) for each crate: where clippy runs and what it checks.

    The run's working directory is the workspace root, where its file names start and its
    Cargo.lock lives; ``--manifest-path`` keeps the check to the crate whose files changed.
    """
    return [(_workspace_root(cargo, crate, work), crate / "Cargo.toml") for crate in crates]
