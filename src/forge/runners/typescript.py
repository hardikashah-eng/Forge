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
        if "typecheck" not in result.checks_run:
            result.checks_run.append("typecheck")
        for line in proc.stdout.splitlines():
            match = _TSC.match(line.strip())
            if not match:
                continue
            path = rel(root, str(project / match["path"]))
            line_no = int(match["line"])
            code = "dependency-missing" if match["code"] in _MISSING else match["code"]
            result.findings.append(
                Finding(kind="type", tool="tsc", code=code, path=path, line=line_no,
                        message=match["msg"], snippet=read_line(root, path, line_no))
            )  # fmt: skip

    def _eslint(
        self, bin_dir: Path, config: Path, project: Path, root: Path, files: list[str],
        result: RunResult, work: Path,
    ) -> None:  # fmt: skip
        proc = run(
            [str(bin_dir / "eslint"), "-c", str(config), "-f", "json", *files],
            project, work,
        )  # fmt: skip
        try:
            data = json.loads(proc.stdout or "[]")
        except json.JSONDecodeError:
            result.checks_failed_to_run["lint"] = (proc.stderr or proc.stdout)[:500]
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
        if "format" not in result.checks_run:
            result.checks_run.append("format")
        for line in (proc.stdout + proc.stderr).splitlines():
            if line.startswith("[warn] ") and not line.startswith("[warn] Code style"):
                path = rel(root, str(project / line.removeprefix("[warn] ").strip()))
                result.findings.append(
                    Finding(kind="format", tool="prettier", code="format", path=path, line=0,
                            message="file is not prettier-formatted", snippet="")
                )  # fmt: skip
