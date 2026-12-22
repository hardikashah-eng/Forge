"""Rust checks: rustfmt (format, static) and cargo clippy (type check and lint).

Compiling a crate runs its build scripts and procedural macros, which is running code
from the PR. Clippy therefore runs only with ``allow_exec`` (a sandbox job with no
secrets). Without it, syntax errors come from the code model's parser, and the type
check and lint are reported as needing the sandbox.
"""

from __future__ import annotations

import json
from pathlib import Path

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
                    if proc.returncode == 1 and "Diff in" in proc.stdout:
                        result.findings.append(
                            Finding(kind="format", tool="rustfmt", code="format", path=path,
                                    line=0, message="file is not rustfmt-formatted", snippet="")
                        )  # fmt: skip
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
            messages = 0
            for line in proc.stdout.splitlines():
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if data.get("reason") != "compiler-message":
                    continue
                messages += 1
                message = data["message"]
                spans = [s for s in message.get("spans", []) if s.get("is_primary")]
                if not spans or message.get("level") not in ("error", "warning"):
                    continue
                path = rel(root, str(crate / spans[0]["file_name"]))
                line_no = int(spans[0]["line_start"])
                code = (message.get("code") or {}).get("code") or "error"
                key = (code, path, line_no, message["message"])
                if key in seen:
                    continue  # the same message from the lib and test targets
                seen.add(key)
                is_error = message["level"] == "error"
                result.findings.append(
                    Finding(kind="type" if is_error else "lint",
                            tool="rustc" if is_error else "clippy", code=code,
                            path=path, line=line_no, message=message["message"],
                            snippet=read_line(root, path, line_no))
                )  # fmt: skip
            if proc.returncode != 0 and messages == 0:
                # cargo itself failed (lock file, registry, manifest): no verdict on the code
                why = (proc.stderr.strip().splitlines() or ["cargo clippy failed"])[-1]
                for name in wanted:
                    result.checks_failed_to_run[name] = f"{rel(root, str(crate))}: {why}"
        return result
