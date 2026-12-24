"""Rust checks: rustfmt (format, static) and cargo clippy (type check and lint).

Compiling a crate runs its build scripts and procedural macros, which is running code
from the PR. Clippy therefore runs only with ``allow_exec`` (a sandbox job with no
secrets). Without it, syntax errors come from the code model's parser, and the type
check and lint are reported as needing the sandbox.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from forge.findings import Finding
from forge.runners import RunResult, read_line
from forge.runners.cargo_workspace import clippy_targets
from forge.runners.common import rel, run, syntax_findings, version_of, which
from forge.standards import Standards

_SUPPORTED = {"format", "typecheck", "lint"}


def _crate_root(root: Path, path: str) -> Path | None:
    current = (root / path).parent
    while True:
        if (current / "Cargo.toml").is_file():
            return current
        if current == root or root not in current.parents:
            return None
        current = current.parent


class RustRunner:
    language = "rust"

    def run(
        self, root: Path, files: list[str], standards: Standards, work: Path,
        allow_exec: bool = False,
    ) -> RunResult:  # fmt: skip
        result = RunResult()
        result.checks_not_supported = sorted(set(standards.checks) - _SUPPORTED)
        if not files:
            return result
        edition = str(standards.toolchain.get("edition", "2021"))
        if "format" in standards.checks:
            rustfmt = which("rustfmt")
            if rustfmt is None:
                result.checks_failed_to_run["format"] = "rustfmt is not installed"
            else:
                result.tool_versions["rustfmt"] = version_of([rustfmt, "--version"], root, work)
                result.checks_run.append("format")
                for path in files:
                    proc = run([rustfmt, "--check", "--edition", edition, path], root, work)
                    _rustfmt_verdict(proc, path, result)
        wanted = [c for c in ("typecheck", "lint") if c in standards.checks]
        if not wanted:
            return result
        if not allow_exec:
            result.checks_need_sandbox += wanted
            result.findings += syntax_findings(root, files)
            return result
        cargo = which("cargo")
        if cargo is None:
            for name in wanted:
                result.checks_failed_to_run[name] = "cargo is not installed"
            return result
        result.tool_versions["rust"] = version_of(["rustc", "--version"], root, work)
        crates = sorted({c for p in files if (c := _crate_root(root, p)) is not None})
        if not crates:
            for name in wanted:
                result.checks_failed_to_run[name] = "no Cargo.toml above the changed files"
            return result
        result.checks_run += wanted
        # restriction lints named by standards rules are off by default; switch them on
        lints = sorted({c for r in standards.active_rules() for c in r.codes_for("clippy")})
        spec = standards.checks.get("lint")
        extra = [str(f) for f in spec.flags] if spec is not None else []
        flags = [*[x for c in lints for x in ("-W", c)], *extra]
        seen: set[tuple[str, str, int, str]] = set()
        # cargo names files relative to the workspace root, so each run is read from there
        for crate, manifest in clippy_targets(cargo, crates, work):
            locked = ["--locked"] if (crate / "Cargo.lock").is_file() else []
            proc = run(
                [cargo, "clippy", "--quiet", "--message-format=json", "--all-targets",
                 "--manifest-path", str(manifest), *locked, "--", *flags],
                crate, work, {"CARGO_TARGET_DIR": str(work / "target")},
            )  # fmt: skip
            _clippy_verdict(proc, root, crate, wanted, seen, result)
        return result


def _note_failure(result: RunResult, check: str, why: str) -> None:
    """Record that ``check`` gave no verdict, keeping reasons from earlier files or crates."""
    earlier = result.checks_failed_to_run.get(check)
    result.checks_failed_to_run[check] = (f"{earlier}\n{why}" if earlier else why)[:500]


def _rustfmt_verdict(proc: subprocess.CompletedProcess[str], path: str, result: RunResult) -> None:
    """Read one ``rustfmt --check`` run: 0 is formatted, 1 with a diff is not formatted.

    rustfmt also exits 1 when it can't format at all (a parse error, a bad ``--edition`` or
    rustfmt.toml, a missing file), printing an error and no diff. That is no verdict, not
    "formatted", so it is recorded as the format check failing to run.
    """
    if proc.returncode == 0:
        return
    if proc.returncode == 1 and "Diff in" in proc.stdout:
        result.findings.append(
            Finding(kind="format", tool="rustfmt", code="format", path=path,
                    line=0, message="file is not rustfmt-formatted", snippet="")
        )  # fmt: skip
        return
    lines = [x.strip() for x in (proc.stderr + proc.stdout).splitlines() if x.strip()]
    error = next((x for x in lines if x.lower().startswith("error")), None)
    where = next((x.removeprefix("--> ") for x in lines if x.startswith("--> ")), None)
    why = error or (lines[-1] if lines else f"rustfmt exited {proc.returncode}")
    _note_failure(result, "format", f"{path}: {why}" + (f" at {where}" if where else ""))


class _ClippyOutput:
    """What one ``cargo clippy --message-format=json`` run said, beyond its findings."""

    def __init__(self) -> None:
        self.located_errors = 0  # errors at a place in the code: a verdict on the code
        self.unlocated_errors: list[str] = []  # errors at no place: a bad flag or setting
        self.lints_not_run: list[str] = []  # lints the standards name that clippy won't run


def _clippy_verdict(
    proc: subprocess.CompletedProcess[str], root: Path, crate: Path, wanted: Sequence[str],
    seen: set[tuple[str, str, int, str]], result: RunResult,
) -> None:  # fmt: skip
    """Turn one crate's clippy run into findings, or into checks that failed to run.

    Cargo exits 101 when it fails to complete (doc.rust-lang.org/cargo, EXIT STATUS); clippy
    warnings alone exit 0. A failed run is a verdict only when the compiler reported an error
    at a place in the code. Otherwise (a bad flag from the standards, a manifest, lock file or
    build script that failed) nothing was checked, whatever messages came before it.
    """
    out = _ClippyOutput()
    for line in proc.stdout.splitlines():
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if data.get("reason") == "compiler-message":
            _clippy_message(data["message"], root, crate, seen, result, out)
    where = rel(root, str(crate))
    if out.lints_not_run and "lint" in wanted:
        names = ", ".join(dict.fromkeys(out.lints_not_run))
        _note_failure(result, "lint", f"{where}: clippy did not run {names}")
    if proc.returncode != 0 and out.located_errors == 0:
        stderr = proc.stderr.strip().splitlines()
        why = "; ".join(dict.fromkeys(out.unlocated_errors)) or (
            stderr[-1] if stderr else f"cargo clippy exited {proc.returncode}"
        )
        for name in wanted:
            _note_failure(result, name, f"{where}: {why}")


def _clippy_message(
    message: dict[str, Any], root: Path, crate: Path, seen: set[tuple[str, str, int, str]],
    result: RunResult, out: _ClippyOutput,
) -> None:  # fmt: skip
    code = (message.get("code") or {}).get("code") or "error"
    level = message.get("level")
    spans = [s for s in message.get("spans", []) if s.get("is_primary")]
    if not spans:
        text = str(message.get("message", ""))
        # E0602: a lint named on the command line that this clippy doesn't know. A removed
        # lint is accepted with a warning and checks nothing. A renamed one still runs.
        if code == "E0602" or (code == "renamed_and_removed_lints" and "has been removed" in text):
            out.lints_not_run.append(text)
        elif level == "error":
            out.unlocated_errors.append(text)
        return
    if level not in ("error", "warning"):
        return
    is_error = level == "error"
    out.located_errors += is_error
    path = rel(root, str(crate / spans[0]["file_name"]))
    line_no = int(spans[0]["line_start"])
    key = (code, path, line_no, message["message"])
    if key in seen:
        return  # the same message from the lib and test targets
    seen.add(key)
    result.findings.append(
        Finding(kind="type" if is_error else "lint",
                tool="rustc" if is_error else "clippy", code=code,
                path=path, line=line_no, message=message["message"],
                snippet=read_line(root, path, line_no))
    )  # fmt: skip
