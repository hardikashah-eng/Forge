"""Rust clippy findings in a Cargo workspace carry the file's real path.

Cargo runs rustc from the workspace root, so the ``file_name`` of a JSON diagnostic is
relative to the root, not to the member crate being checked. These tests pin that a
finding in ``crates/core/src/lib.rs`` is reported there (not under
``crates/core/crates/core/...``), with its snippet, and once even when a second changed
member depends on it.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from forge import standards
from forge.runners import cargo_workspace, rust
from forge.runners.cargo_workspace import clippy_targets
from forge.runners.rust import RustRunner

WORKSPACE = '[workspace]\nmembers = ["crates/core", "crates/app"]\nresolver = "2"\n'
CORE_LIB = "pub fn x() -> i32 {\n    let v = 1;\n    return v;\n}\n"
APP_LIB = "pub fn y() -> i32 {\n    let v = core::x();\n    return v;\n}\n"
CHANGED = ["crates/core/src/lib.rs", "crates/app/src/lib.rs"]


def _package(name: str, deps: str = "") -> str:
    return f'[package]\nname = "{name}"\nversion = "0.1.0"\nedition = "2021"\n{deps}'


def _workspace(root: Path) -> Path:
    files = {
        "Cargo.toml": WORKSPACE,
        "crates/core/Cargo.toml": _package("core"),
        "crates/core/src/lib.rs": CORE_LIB,
        "crates/app/Cargo.toml": _package("app", '\n[dependencies]\ncore = { path = "../core" }\n'),
        "crates/app/src/lib.rs": APP_LIB,
    }
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _done(cmd: list[str], stdout: str, code: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(cmd, code, stdout=stdout, stderr="")


def _diagnostic(file_name: str) -> str:
    """One clippy warning as cargo prints it, at line 3 of ``file_name``."""
    span = {"file_name": file_name, "line_start": 3, "is_primary": True}
    message = {
        "level": "warning",
        "message": "unneeded `return` statement",
        "code": {"code": "clippy::needless_return"},
        "spans": [span],
    }
    return json.dumps({"reason": "compiler-message", "message": message})


class _FakeCargo:
    """Answers the cargo commands the runner makes the way cargo does in a workspace."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.clippy_cwds: list[Path] = []

    def __call__(
        self,
        cmd: list[str],
        cwd: Path,
        work: Path,
        extra: dict[str, str] | None = None,
        timeout: int = 900,
    ) -> subprocess.CompletedProcess[str]:
        if "locate-project" in cmd:
            return _done(cmd, f"{self.root / 'Cargo.toml'}\n")
        if "clippy" in cmd:
            self.clippy_cwds.append(cwd)
            manifest = (
                Path(cmd[cmd.index("--manifest-path") + 1]) if "--manifest-path" in cmd else cwd
            )
            # rustc runs from the workspace root; a dependent's run repeats the core warning
            names = ["crates/core/src/lib.rs"]
            if "app" in str(manifest):
                names.append("crates/app/src/lib.rs")
            return _done(cmd, "\n".join(_diagnostic(n) for n in names) + "\n")
        return _done(cmd, "")


def _run_fake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[list[tuple[str, int, str]], _FakeCargo]:
    root = _workspace(tmp_path / "repo")
    fake = _FakeCargo(root)
    monkeypatch.setattr(rust, "run", fake)
    monkeypatch.setattr(cargo_workspace, "run", fake)
    monkeypatch.setattr(rust, "which", lambda *names: "/usr/bin/" + names[0])
    monkeypatch.setattr(rust, "version_of", lambda *args: "1.97.0")
    std = standards.load("rust").standards
    result = RustRunner().run(root, CHANGED, std, tmp_path / "work", allow_exec=True)
    assert result.checks_failed_to_run == {}
    return sorted((f.path, f.line, f.snippet) for f in result.findings), fake


def test_member_findings_are_read_from_the_workspace_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    findings, _ = _run_fake(tmp_path, monkeypatch)
    assert findings == [
        ("crates/app/src/lib.rs", 3, "return v;"),
        ("crates/core/src/lib.rs", 3, "return v;"),
    ]


def test_clippy_runs_at_the_workspace_root_for_each_changed_member(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, fake = _run_fake(tmp_path, monkeypatch)
    assert fake.clippy_cwds == [fake.root, fake.root]


def test_targets_name_each_member_manifest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _workspace(tmp_path / "repo")
    monkeypatch.setattr(cargo_workspace, "run", _FakeCargo(root))
    crates = [root / "crates/app", root / "crates/core"]
    assert clippy_targets("cargo", crates, tmp_path / "work") == [
        (root, root / "crates/app/Cargo.toml"),
        (root, root / "crates/core/Cargo.toml"),
    ]


@pytest.mark.parametrize(
    "stdout, code",
    [("", 101), ("not a path\n", 0), ("/elsewhere/Cargo.lock\n", 0)],
)
def test_a_crate_cargo_cannot_place_is_its_own_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stdout: str, code: int
) -> None:
    crate = tmp_path / "crate"
    monkeypatch.setattr(cargo_workspace, "run", lambda cmd, *a, **k: _done(cmd, stdout, code))
    assert clippy_targets("cargo", [crate], tmp_path / "work") == [(crate, crate / "Cargo.toml")]


def test_a_crate_whose_cargo_cannot_start_is_its_own_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("cargo")

    crate = tmp_path / "crate"
    monkeypatch.setattr(cargo_workspace, "run", missing)
    assert clippy_targets("cargo", [crate], tmp_path / "work") == [(crate, crate / "Cargo.toml")]


@pytest.mark.skipif(shutil.which("cargo") is None, reason="cargo is not installed")
def test_real_cargo_workspace_findings(tmp_path: Path) -> None:
    root = _workspace(tmp_path / "repo")
    std = standards.load("rust").standards
    result = RustRunner().run(root, CHANGED, std, tmp_path / "work", allow_exec=True)
    if result.checks_failed_to_run:
        pytest.skip(f"cargo could not run here: {result.checks_failed_to_run}")
    found = sorted(
        (f.path, f.line, f.snippet) for f in result.findings if f.code == "clippy::needless_return"
    )
    assert found == [
        ("crates/app/src/lib.rs", 3, "return v;"),
        ("crates/core/src/lib.rs", 3, "return v;"),
    ]
