"""TypeScript checks: tsc (type check), ESLint with Forge's own config (lint) and Prettier
(format), all pinned and installed by Forge into its own toolchain directory.

Nothing from the tree runs. The repo's ESLint and Prettier JavaScript configs are never
loaded, since loading them would execute them. Prettier uses a JSON or YAML config if
the repo has one without plugins. Dependencies are installed with --ignore-scripts, so
install scripts don't run either.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from forge.findings import Finding
from forge.runners import RunResult, read_line
from forge.runners.common import rel, run, which
from forge.standards import Standards

_SUPPORTED = {"format", "typecheck", "lint"}
_TSC = re.compile(r"^(?P<path>[^(]+)\((?P<line>\d+),\d+\): error (?P<code>TS\d+): (?P<msg>.+)$")
_MISSING = {"TS2307", "TS7016", "TS2688"}  # cannot find module / declaration / type library
# A project-level error has no file position ("error TS18003: No inputs were found ...").
_TSC_GLOBAL = re.compile(r"^error (?P<code>TS\d+): (?P<msg>.+)$")

ESLINT_CONFIG = """import tseslint from "typescript-eslint";
export default tseslint.config(
  ...tseslint.configs.recommendedTypeChecked,
  {
    languageOptions: {
      parserOptions: { projectService: true, tsconfigRootDir: process.cwd() },
    },
    rules: RULES,
  },
);
"""


def eslint_config(standards: Standards) -> str:
    """Forge's ESLint config: typescript-eslint's type-checked recommended set, plus every
    rule the standards name (so a rule outside the recommended set is still enforced)."""
    codes = sorted({c for r in standards.active_rules() for c in r.codes_for("eslint")})
    return ESLINT_CONFIG.replace("RULES", json.dumps({c: "error" for c in codes}))


def toolchain(standards: Standards, work: Path) -> Path | None:
    """Install the pinned TypeScript, ESLint and Prettier once, outside the tree."""
    npm = which("npm")
    if npm is None:
        return None
    pins = standards.toolchain
    packages = [
        f"typescript@{pins.get('typescript', '5.9.3')}",
        f"eslint@{pins.get('eslint', '9.39.1')}",
        f"@eslint/js@{pins.get('eslint', '9.39.1')}",
        f"typescript-eslint@{pins.get('typescript-eslint', '8.76.0')}",
        f"prettier@{pins.get('prettier', '3.10.3')}",
    ]
    key = "-".join(p.replace("/", "_") for p in packages)
    prefix = Path.home() / ".cache" / "forge" / "node" / key
    if not (prefix / "node_modules" / ".bin" / "eslint").exists():
        prefix.mkdir(parents=True, exist_ok=True)
        proc = run([npm, "install", "--silent", "--no-audit", "--no-fund", "--ignore-scripts",
                    "--prefix", str(prefix), *packages], prefix, work)  # fmt: skip
        if proc.returncode != 0:
            return None
    return prefix


def _version(prefix: Path, package: str) -> str:
    data = json.loads((prefix / "node_modules" / package / "package.json").read_text())
    return str(data.get("version", "unknown"))


def _failed(result: RunResult, check: str, why: str) -> None:
    """Record a check that didn't run; a second project's reason is added to the first's."""
    earlier = result.checks_failed_to_run.get(check)
    joined = f"{earlier}\n{why}" if earlier else why
    result.checks_failed_to_run[check] = joined[:500]


def _tsc_output(stdout: str, project: Path, root: Path) -> tuple[list[Finding], list[str]]:
    """tsc's diagnostics as findings, and its project-level errors.

    A project-level error is one with no file position, or one in a JSON config file (an
    option tsc rejects): with either, tsc may not type check the files at all. A type
    library it can't find is a missing dependency instead, like an unresolved import.
    """
    findings: list[Finding] = []
    problems: list[str] = []
    config = project / "tsconfig.json"
    for raw in stdout.splitlines():
        line = raw.strip()
        if match := _TSC.match(line):
            path = rel(root, str(project / match["path"]))
            line_no = int(match["line"])
            if path.endswith(".json") and match["code"] not in _MISSING:
                problems.append(line)
                continue
            code = "dependency-missing" if match["code"] in _MISSING else match["code"]
            findings.append(
                Finding(kind="type", tool="tsc", code=code, path=path, line=line_no,
                        message=match["msg"], snippet=read_line(root, path, line_no))
            )  # fmt: skip
        elif match := _TSC_GLOBAL.match(line):
            if match["code"] not in _MISSING:
                problems.append(line)
                continue
            findings.append(
                Finding(kind="type", tool="tsc", code="dependency-missing",
                        path=rel(root, str(config if config.is_file() else project)), line=0,
                        message=match["msg"], snippet="")
            )  # fmt: skip
    return findings, problems


def _project_root(root: Path, path: str) -> Path:
    current = (root / path).parent
    while current != root and root in current.parents:
        if (current / "tsconfig.json").is_file():
            return current
        current = current.parent
    return root


class TypeScriptRunner:
    language = "typescript"

    def run(
        self, root: Path, files: list[str], standards: Standards, work: Path,
        allow_exec: bool = False,
    ) -> RunResult:  # fmt: skip
        result = RunResult()
        result.checks_not_supported = sorted(set(standards.checks) - _SUPPORTED)
        if not files:
            return result
        wanted = sorted(set(standards.checks) & _SUPPORTED)
        prefix = toolchain(standards, work)
        if prefix is None:
            for name in wanted:
                result.checks_failed_to_run[name] = "could not install the pinned Node tools"
            return result
        bin_dir = prefix / "node_modules" / ".bin"
        config = eslint_config(standards)
        name = f"forge-eslint.{hashlib.sha256(config.encode()).hexdigest()[:12]}.config.mjs"
        (prefix / name).write_text(config, encoding="utf-8")
        result.tool_versions.update({
            "typescript": _version(prefix, "typescript"),
            "eslint": _version(prefix, "eslint"),
            "prettier": _version(prefix, "prettier"),
        })  # fmt: skip
        projects: dict[Path, list[str]] = {}
        for path in files:
            projects.setdefault(_project_root(root, path), []).append(path)
        for project, members in sorted(projects.items()):
            self._dependencies(project, work)
            local = [rel(project, str(root / p)) for p in members]
            if "typecheck" in wanted:
                self._tsc(bin_dir, project, root, result, work)
            if "lint" in wanted:
                self._eslint(bin_dir, prefix / name, project, root, local, result, work)
            if "format" in wanted:
                self._prettier(bin_dir, project, root, local, result, work)
        return result

    def _dependencies(self, project: Path, work: Path) -> None:
        if not (project / "package.json").is_file() or (project / "node_modules").exists():
            return
        npm = which("npm")
        if npm is None:
            return
        verb = "ci" if (project / "package-lock.json").is_file() else "install"
        run([npm, verb, "--silent", "--no-audit", "--no-fund", "--ignore-scripts"], project, work)

    def _tsc(self, bin_dir: Path, project: Path, root: Path, result: RunResult,
             work: Path) -> None:  # fmt: skip
        args = [str(bin_dir / "tsc"), "--noEmit", "--pretty", "false"]
        if (project / "tsconfig.json").is_file():
            args += ["-p", "tsconfig.json"]
        proc = run(args, project, work)
        findings, problems = _tsc_output(proc.stdout, project, root)
        # tsc exits 0 when clean and 1 or 2 when it reports diagnostics. Anything else, a
        # project-level error (which makes tsc skip type checking the files), or a non-zero
        # exit with nothing tsc-shaped said (a crash) means the files weren't type checked.
        if proc.returncode != 0 and (proc.returncode not in (1, 2) or problems or not findings):
            why = "\n".join(problems) or (proc.stderr or proc.stdout).strip()
            _failed(result, "typecheck", why or f"tsc exited {proc.returncode}")
            return
        if "typecheck" not in result.checks_run:
            result.checks_run.append("typecheck")
        result.findings += findings

    def _eslint(
        self, bin_dir: Path, config: Path, project: Path, root: Path, files: list[str],
        result: RunResult, work: Path,
    ) -> None:  # fmt: skip
        proc = run(
            [str(bin_dir / "eslint"), "-c", str(config), "-f", "json", *files],
            project, work,
        )  # fmt: skip
        # ESLint exits 0 (no errors) or 1 (errors found); 2 is a configuration problem or an
        # internal error (such as a rule the standards name that the pinned plugins lack), and
        # its empty output must not read as "no findings".
        text = proc.stdout or ("[]" if proc.returncode == 0 else "")
        try:
            data = json.loads(text) if proc.returncode in (0, 1) else None
        except json.JSONDecodeError:
            data = None
        if not isinstance(data, list):
            why = (proc.stderr or proc.stdout).strip()
            _failed(result, "lint", why or f"eslint exited {proc.returncode}")
            return
        if "lint" not in result.checks_run:
            result.checks_run.append("lint")
        for entry in data:
            path = rel(root, entry["filePath"])
            for message in entry.get("messages", []):
                line_no = int(message.get("line") or 0)
                result.findings.append(
                    Finding(kind="lint", tool="eslint", code=str(message.get("ruleId") or "parse"),
                            path=path, line=line_no, message=str(message.get("message", "")),
                            snippet=read_line(root, path, line_no))
                )  # fmt: skip

    def _prettier(
        self, bin_dir: Path, project: Path, root: Path, files: list[str], result: RunResult,
        work: Path,
    ) -> None:  # fmt: skip
        args = [str(bin_dir / "prettier"), "--check", "--no-editorconfig"]
        names = (".prettierrc", ".prettierrc.json", ".prettierrc.yaml", ".prettierrc.yml")
        config = next((project / n for n in names if (project / n).is_file()), None)
        if config is not None and "plugins" not in config.read_text(errors="replace"):
            args += ["--config", str(config)]
        else:
            args += ["--no-config"]
        proc = run([*args, *files], project, work)
        lines = (proc.stdout + proc.stderr).splitlines()
        errors = [line for line in lines if line.startswith("[error] ")]
        unformatted = [
            line.removeprefix("[warn] ").strip() for line in lines
            if line.startswith("[warn] ") and not line.startswith("[warn] Code style")
        ]  # fmt: skip
        # Prettier exits 0 when every file is formatted and 1 when some aren't, but it also
        # exits 1 on an invalid config, with only [error] lines; 2 is "something's wrong".
        if proc.returncode != 0 and (proc.returncode != 1 or errors or not unformatted):
            why = "\n".join(errors) or (proc.stderr or proc.stdout).strip()
            _failed(result, "format", why or f"prettier exited {proc.returncode}")
            return
        if "format" not in result.checks_run:
            result.checks_run.append("format")
        for name in unformatted:
            path = rel(root, str(project / name))
            result.findings.append(
                Finding(kind="format", tool="prettier", code="format", path=path, line=0,
                        message="file is not prettier-formatted", snippet="")
            )  # fmt: skip
