"""Go checks: gofmt (format), go build (type check) and go vet (lint).

None of them runs code from the tree: ``go build`` compiles (cgo compiles C) and ``go vet``
analyzes. Module dependencies are downloaded as pinned by go.sum.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from forge.findings import Finding
from forge.runners import RunResult, read_line
from forge.runners.common import rel, run, version_of, which
from forge.standards import Standards

_SUPPORTED = {"format", "typecheck", "lint"}
_POS = re.compile(r"^(?P<path>[^\s:][^:]*\.go):(?P<line>\d+)(?::\d+)?: (?P<msg>.+)$")
_MISSING = ("no required module provides", "cannot find module", "missing go.sum entry")


def _module_root(root: Path, path: str) -> Path | None:
    current = (root / path).parent
    while True:
        if (current / "go.mod").is_file():
            return current
        if current == root or root not in current.parents:
            return None
        current = current.parent


def ignored_by_go(root: Path, path: str) -> bool:
    """Whether the go tool leaves this file out of every package (``go help packages``):
    it sits under a directory named ``testdata``, or its name or a directory between it and
    its module root starts with ``.`` or ``_``. Such files are fixtures and scratch code that
    ``go build``, ``go vet`` and ``go fmt`` never see, so the checks don't see them either."""
    parts = path.split("/")
    if "testdata" in parts[:-1]:
        return True
    module = _module_root(root, path)
    inside = (root / path).relative_to(module).parts if module is not None else tuple(parts)
    return any(part.startswith((".", "_")) for part in inside)


class GoRunner:
    language = "go"

    def run(
        self, root: Path, files: list[str], standards: Standards, work: Path,
        allow_exec: bool = False,
    ) -> RunResult:  # fmt: skip
        result = RunResult()
        result.checks_not_supported = sorted(set(standards.checks) - _SUPPORTED)
        files = [f for f in files if not ignored_by_go(root, f)]
        if not files:
            return result
        go = which("go")
        if go is None:
            for name in sorted(set(standards.checks) & _SUPPORTED):
                result.checks_failed_to_run[name] = "go is not installed"
            return result
        result.tool_versions["go"] = version_of([go, "version"], root, work)
        extra = {"GOPATH": str(work / "gopath"), "GOCACHE": str(work / "gocache"),
                 "GOFLAGS": "-mod=mod", "CGO_ENABLED": "0"}  # fmt: skip
        if "format" in standards.checks:
            gofmt = which("gofmt")
            if gofmt is None:
                result.checks_failed_to_run["format"] = "gofmt is not installed"
            else:
                proc = run([gofmt, "-l", *files], root, work, extra)
                result.checks_run.append("format")
                for path in sorted(set(proc.stdout.split())):
                    result.findings.append(
                        Finding(kind="format", tool="gofmt", code="format", path=rel(root, path),
                                line=0, message="file is not gofmt-formatted", snippet="")
                    )  # fmt: skip
        packages: dict[Path, set[str]] = {}
        for path in files:
            module = _module_root(root, path)
            if module is not None:
                pkg = "./" + ((root / path).parent.relative_to(module).as_posix() or ".")
                packages.setdefault(module, set()).add(pkg.rstrip("/") or ".")
        if not packages:
            for name in ("typecheck", "lint"):
                if name in standards.checks:
                    result.checks_failed_to_run[name] = "no go.mod above the changed files"
            return result
        for module, pkgs in sorted(packages.items()):
            if "typecheck" in standards.checks:
                self._build(go, module, root, sorted(pkgs), work, extra, result)
            if "lint" in standards.checks:
                self._vet(go, module, root, sorted(pkgs), work, extra, result)
        return result

    def _build(
        self, go: str, module: Path, root: Path, pkgs: list[str], work: Path,
        extra: dict[str, str], result: RunResult,
    ) -> None:  # fmt: skip
        proc = run([go, "build", "-o", "/dev/null", *pkgs], module, work, extra)
        if "typecheck" not in result.checks_run:
            result.checks_run.append("typecheck")
        for line in (proc.stdout + proc.stderr).splitlines():
            match = _POS.match(line.strip())
            if not match:
                continue
            path = rel(root, str(module / match["path"]))
            msg = match["msg"]
            code = "dependency-missing" if any(m in msg for m in _MISSING) else "compile-error"
            result.findings.append(
                Finding(kind="type", tool="go-build", code=code, path=path,
                        line=int(match["line"]), message=msg,
                        snippet=read_line(root, path, int(match["line"])))
            )  # fmt: skip

    def _vet(
        self, go: str, module: Path, root: Path, pkgs: list[str], work: Path,
        extra: dict[str, str], result: RunResult,
    ) -> None:  # fmt: skip
        proc = run([go, "vet", "-json", *pkgs], module, work, extra)
        text = proc.stderr + proc.stdout
        findings = _vet_findings(text, root)
        # Vet exits non-zero when it reports a problem or is invoked wrongly. A non-zero exit
        # with no diagnostics and no error in the package's own code (which the type check
        # reports) is vet itself failing: a bad flag, go.mod or toolchain. That isn't "clean".
        if proc.returncode != 0 and not findings and not _package_errors(text):
            why = text.strip()[:500] or f"go vet exited {proc.returncode}"
            earlier = result.checks_failed_to_run.get("lint")
            result.checks_failed_to_run["lint"] = f"{earlier}\n{why}"[:500] if earlier else why
            return
        if "lint" not in result.checks_run:
            result.checks_run.append("lint")
        result.findings += findings


def _package_errors(text: str) -> bool:
    """Whether go vet's output names an error at a position in a .go file: code that
    doesn't build or imports a module that can't be found, not a vet that couldn't start."""
    return any(_POS.match(line.strip().removeprefix("vet: ")) for line in text.splitlines())


def _vet_findings(text: str, root: Path) -> list[Finding]:
    """The diagnostics in go vet's -json output."""
    findings: list[Finding] = []
    for blob in re.findall(r"^\{.*?^\}", text, flags=re.M | re.S):
        try:
            data = json.loads(blob)
        except json.JSONDecodeError:
            continue
        for analyzers in data.values():
            for analyzer, diagnostics in analyzers.items():
                for diag in diagnostics if isinstance(diagnostics, list) else []:
                    posn = str(diag.get("posn", ""))
                    match = re.match(r"^(.*\.go):(\d+)", posn)
                    if not match:
                        continue
                    path = rel(root, match[1])
                    line = int(match[2])
                    findings.append(
                        Finding(kind="lint", tool="go-vet", code=analyzer, path=path,
                                line=line, message=str(diag.get("message", "")),
                                snippet=read_line(root, path, line))
                    )  # fmt: skip
    return findings
