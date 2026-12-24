"""Python checks: ruff (lint), ruff format (format) and mypy (type), all run in isolated mode.

Isolated mode means the standards file is the only source of configuration, so two
machines (or two agents) running the same pinned tools on the same tree get the same
findings.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from forge.findings import Finding
from forge.runners import RunResult, read_line
from forge.standards import CheckSpec, Standards

_MYPY_LINE = re.compile(
    r"^(?P<path>[^:\n]+):(?P<line>\d+):(?:\d+:)? error: "
    r"(?P<msg>.*?)(?:  \[(?P<code>[a-z0-9-]+)\])?$"
)
_SUPPORTED_CHECKS = {"lint", "format", "typecheck"}


def _tool(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run a pinned check tool on an exported tree without ever importing code from it.

    ``-P`` keeps the working directory (the PR's tree) off ``sys.path``, so a PR that adds a
    ``mypy/`` or ``ruff/`` package can't replace the tool. ``-E`` and the minimal
    environment keep ``PYTHONPATH``, tokens and other secrets away from the tools.
    """
    env = {"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
    return subprocess.run(
        [sys.executable, "-E", "-P", "-m", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def _version(module: str, cwd: Path) -> str:
    out = _tool(module, "--version", cwd=cwd).stdout.strip()
    match = re.search(r"\d+\.\d+(?:\.\d+)?", out)
    return match.group(0) if match else "unknown"


def _ruff_config_args(spec: CheckSpec) -> list[str]:
    args = ["--isolated"]
    if spec.line_length is not None:
        args += ["--line-length", str(spec.line_length)]
    if spec.target_version is not None:
        args += ["--target-version", spec.target_version]
    if spec.per_file_ignores:
        table = ", ".join(
            f"{json.dumps(pattern)} = {json.dumps(codes)}"
            for pattern, codes in sorted(spec.per_file_ignores.items())
        )
        args += ["--config", f"lint.per-file-ignores = {{ {table} }}"]
    return args


def _known_ruff_codes(root: Path) -> set[str]:
    """Every rule code the pinned ruff has and hasn't removed (empty if it can't say)."""
    proc = _tool("ruff", "rule", "--all", "--output-format", "json", cwd=root)
    try:
        items = json.loads(proc.stdout or "[]") if proc.returncode == 0 else []
    except json.JSONDecodeError:
        return set()
    if not isinstance(items, list):
        return set()
    return {
        str(item["code"])
        for item in items
        if isinstance(item, dict)
        and "code" in item
        and not (isinstance(item.get("status"), dict) and "Removed" in item["status"])
    }


def _rule_only_codes(spec: CheckSpec, standards: Standards, root: Path) -> list[str]:
    """Ruff codes an active standards rule names that the lint selection leaves out.

    ``py.no-print-in-library`` names T201, which the default selection (E, F, B, I, UP,
    S) doesn't take in, so ruff never reported it and the rule never fired. Forge asks
    ruff for these codes too, as the other runners enable every rule their standards name.
    With no ``select``, ruff's own default applies; every rule code is then added, which
    changes nothing for codes the default already has. Codes the pinned ruff doesn't know
    are left out, as before: asking for them would make ruff refuse to lint at all.
    """
    codes = {c for r in standards.active_rules() for c in r.codes_for("ruff")}
    wanted = [c for c in codes if not any(s == "ALL" or c.startswith(s) for s in spec.select)]
    if not wanted:
        return []
    known = _known_ruff_codes(root)
    return sorted(c for c in wanted if c in known)


def _in_rule_scope(
    findings: list[Finding], extra: Sequence[str], standards: Standards
) -> list[Finding]:
    """The findings without those of a rule-only code at a path none of its rules covers.

    Ruff ran such a code only for Forge's rules, so where they don't apply (a test file a
    rule excludes, a file outside its ``paths``) the code was never part of the check.
    """
    added = set(extra)
    if not added:
        return findings
    rules = standards.active_rules()
    return [
        f
        for f in findings
        if f.tool != "ruff"
        or f.code not in added
        or any(f.code in r.codes_for("ruff") and r.applies_to(f.path) for r in rules)
    ]


class PythonRunner:
    language = "python"

    def run(
        self,
        root: Path,
        files: list[str],
        standards: Standards,
        work: Path,
        allow_exec: bool = False,
    ) -> RunResult:
        result = RunResult()
        for name in sorted(standards.checks):
            if name not in _SUPPORTED_CHECKS:
                result.checks_not_supported.append(name)
        if not files:
            return result
        checks = standards.checks
        if "lint" in checks:
            extra = _rule_only_codes(checks["lint"], standards, root)
            self._lint(root, files, checks["lint"], result, extra)
            result.findings = _in_rule_scope(result.findings, extra, standards)
        if "format" in checks:
            self._format(root, files, checks["format"], result)
        if "typecheck" in checks:
            self._typecheck(root, files, checks["typecheck"], work, result)
        return result

    def _lint(
        self,
        root: Path,
        files: list[str],
        spec: CheckSpec,
        result: RunResult,
        extra: Sequence[str] = (),
    ) -> None:
        args = ["ruff", "check", "--output-format", "json", "--no-cache", "--exit-zero"]
        args += _ruff_config_args(spec)
        if extra:  # codes only Forge's rules name; ruff adds them to its selection
            args += ["--extend-select", ",".join(extra)]
        if spec.select:
            args += ["--select", ",".join(spec.select)]
        proc = _tool(*args, "--", *files, cwd=root)
        # With --exit-zero ruff exits 0 whatever it finds; anything else (2: a selector or
        # setting it doesn't know, 1: no ruff in this interpreter) means it didn't lint, and
        # its empty output must not read as "no findings".
        try:
            items = json.loads(proc.stdout or "[]") if proc.returncode == 0 else None
        except json.JSONDecodeError:
            items = None
        if not isinstance(items, list):
            why = (proc.stderr or proc.stdout).strip()[:500] or f"ruff exited {proc.returncode}"
            result.checks_failed_to_run["lint"] = why
            return
        result.checks_run.append("lint")
        result.tool_versions["ruff"] = _version("ruff", root)
        for item in items:
            path = Path(item["filename"]).resolve().relative_to(root.resolve()).as_posix()
            line = int(item["location"]["row"])
            result.findings.append(
                Finding(
                    kind="lint",
                    tool="ruff",
                    code=str(item.get("code") or "syntax"),
                    path=path,
                    line=line,
                    message=str(item["message"]),
                    snippet=read_line(root, path, line),
                )
            )

    def _format(self, root: Path, files: list[str], spec: CheckSpec, result: RunResult) -> None:
        args = ["ruff", "format", "--check", "--no-cache", "--output-format", "json"]
        args += _ruff_config_args(spec)
        proc = _tool(*args, "--", *files, cwd=root)
        try:
            items = json.loads(proc.stdout or "[]") if proc.returncode in (0, 1) else None
        except json.JSONDecodeError:
            items = None
        if items is None:
            result.checks_failed_to_run["format"] = (proc.stderr or proc.stdout).strip()[:500]
            return
        result.checks_run.append("format")
        result.tool_versions.setdefault("ruff", _version("ruff", root))
        unformatted = {
            Path(item["filename"]).resolve().relative_to(root.resolve()).as_posix()
            for item in items
        }
        for path in sorted(unformatted):  # one finding per file, however many edits it needs
            result.findings.append(
                Finding(
                    kind="format",
                    tool="ruff-format",
                    code="format",
                    path=path,
                    line=0,
                    message="file is not formatted",
                    snippet="",
                )
            )

    def _typecheck(
        self, root: Path, files: list[str], spec: CheckSpec, work: Path, result: RunResult
    ) -> None:
        work.mkdir(parents=True, exist_ok=True)
        empty_config = work / "mypy-empty.ini"
        empty_config.write_text("[mypy]\n", encoding="utf-8")
        args = [
            "mypy",
            *spec.flags,
            "--config-file",
            str(empty_config),
            "--follow-imports=silent",
            "--no-error-summary",
            "--show-error-codes",
            "--no-color-output",
            "--no-pretty",
        ]
        # mypy refuses to check two files with the same module name in one run ("Duplicate
        # module named"), so files like a/main.py and b/main.py are checked in separate runs.
        outputs: list[str] = []
        for i, group in enumerate(_mypy_groups(root, files)):
            cache = work / ("mypy-cache" if i == 0 else f"mypy-cache-{i}")
            proc = _tool(*args, "--cache-dir", str(cache), "--", *group, cwd=root)
            if proc.returncode not in (0, 1):
                failed = (proc.stderr or proc.stdout).strip()[:500]
                result.checks_failed_to_run["typecheck"] = failed
                return
            outputs.append(proc.stdout)
        result.checks_run.append("typecheck")
        result.tool_versions["mypy"] = _version("mypy", root)
        found: list[Finding] = []
        for raw in "\n".join(outputs).splitlines():
            match = _MYPY_LINE.match(raw)
            if not match:
                continue
            path = Path(match["path"]).as_posix()
            line = int(match["line"])
            found.append(
                Finding(
                    kind="type",
                    tool="mypy",
                    code=match["code"] or "error",
                    path=path,
                    line=line,
                    message=match["msg"],
                    snippet=read_line(root, path, line),
                )
            )
        result.findings += unseen_import_effects(found)


# Errors mypy reports only because an import it couldn't resolve is typed as Any: an
# untyped decorator, returning Any, an ignore that's only unused because the real error
# can't be seen. With the dependency installed they may vanish, or be real.
_UNSEEN = {"import-not-found", "import-untyped"}
_ANY_LEAKS = {"untyped-decorator", "no-any-return", "unused-ignore", "no-untyped-call",
              "no-any-unimported"}  # fmt: skip


def unseen_import_effects(findings: list[Finding]) -> list[Finding]:
    """Re-code type errors caused by unresolved imports as evidence gaps, not defects.

    In a file where mypy couldn't resolve an import, errors that only arise from Any
    leaking out of that import are coded ``import-not-found/<code>``, which the standards'
    evidence tier (prefix ``import-not-found``) treats as missing evidence. They are still
    listed, never hidden.
    """
    blind = {f.path for f in findings if f.code in _UNSEEN}
    out: list[Finding] = []
    for f in findings:
        leaked = f.code in _ANY_LEAKS or (f.code == "misc" and "Any" in f.message)
        if f.path in blind and leaked:
            f = f.model_copy(
                update={
                    "code": f"import-not-found/{f.code}",
                    "message": f"{f.message} (may only be because an import in this file "
                    "couldn't be resolved)",
                }
            )
        out.append(f)
    return out


def _mypy_module(root: Path, path: str) -> str:
    """The module name mypy gives a file it is passed: packages up to the first directory
    without an ``__init__.py`` (mypy's default, without ``--explicit-package-bases``)."""
    rel = Path(path)
    names = [] if rel.stem == "__init__" else [rel.stem]
    directory = rel.parent
    while directory.name and any(
        (root / directory / init).is_file() for init in ("__init__.py", "__init__.pyi")
    ):
        names.insert(0, directory.name)
        directory = directory.parent
    return ".".join(names)


def _mypy_groups(root: Path, files: list[str]) -> list[list[str]]:
    """Split files into as few mypy runs as keep each module name once per run, in order.

    Without a duplicate this is one run of all the files, as before.
    """
    groups: list[tuple[set[str], list[str]]] = []
    for path in files:
        module = _mypy_module(root, path)
        group = next((g for g in groups if module not in g[0]), None)
        if group is None:
            group = (set(), [])
            groups.append(group)
        group[0].add(module)
        group[1].append(path)
    return [paths for _, paths in groups]
