"""JavaScript checks: tsc with ``--allowJs --checkJs`` (type check), ESLint's own
recommended rules with Forge's config (lint) and Prettier (format), all pinned and
installed by Forge into its own toolchain directory.

As for TypeScript, nothing from the tree runs: the repo's ESLint and Prettier JavaScript
configs are never loaded, and dependencies are installed with --ignore-scripts.

Differences from TypeScript:

- tsc type checks the JavaScript files from inferred types. It uses the nearest
  ``tsconfig.json`` or ``jsconfig.json`` with ``--allowJs --checkJs`` added; with neither,
  it checks the PR's files directly with Forge's defaults. Diagnostics in TypeScript files
  are left to the TypeScript runner, so a mixed project's errors aren't counted twice.
- ESLint runs ``@eslint/js`` recommended, without type information, with Node and browser
  globals, and Jest's in test files (Vitest's ``globals: true`` uses the same names).
- Built and minified files (``*.min.js``, bundles, chunks) are never checked: nobody
  wrote them by hand, as the quality dimensions already treat them.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from forge.findings import Finding
from forge.runners import RunResult
from forge.runners.common import rel, run, which
from forge.runners.typescript import TypeScriptRunner, _failed, _tsc_output, _version
from forge.standards import Standards

_SUPPORTED = {"format", "typecheck", "lint"}
_GENERATED = (".min.js", ".min.mjs", ".min.cjs", ".bundle.js", ".chunk.js")
_TS_SUFFIXES = (".ts", ".tsx", ".mts", ".cts")
_CONFIGS = ("tsconfig.json", "jsconfig.json")
# With no project config: modern syntax, ES modules and CommonJS both allowed.
_NO_CONFIG = ["--target", "es2022", "--module", "preserve", "--skipLibCheck"]

ESLINT_CONFIG = """import js from "@eslint/js";
import globals from "globals";
export default [
  js.configs.recommended,
  {
    files: ["**/*.js", "**/*.jsx", "**/*.mjs", "**/*.cjs"],
    languageOptions: {
      ecmaVersion: "latest",
      globals: { ...globals.node, ...globals.browser },
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
    rules: RULES,
  },
  { files: TESTS, languageOptions: { globals: globals.jest } },
];
"""


def eslint_config(standards: Standards) -> str:
    """Forge's ESLint config for JavaScript: ``@eslint/js`` recommended, plus every rule
    the standards name, with test globals in the standards' test paths."""
    codes = sorted({c for r in standards.active_rules() for c in r.codes_for("eslint")})
    tests = sorted(set(standards.tests.paths)) or ["**/*.test.js"]
    return ESLINT_CONFIG.replace("RULES", json.dumps({c: "error" for c in codes})).replace(
        "TESTS", json.dumps(tests)
    )


def toolchain(standards: Standards, work: Path) -> Path | None:
    """Install the pinned TypeScript, ESLint, globals and Prettier once, outside the tree."""
    npm = which("npm")
    if npm is None:
        return None
    pins = standards.toolchain
    packages = [
        f"typescript@{pins.get('typescript', '5.9.3')}",
        f"eslint@{pins.get('eslint', '9.39.1')}",
        f"@eslint/js@{pins.get('eslint', '9.39.1')}",
        f"globals@{pins.get('globals', '17.15.1')}",
        f"prettier@{pins.get('prettier', '3.10.3')}",
    ]
    key = "js-" + "-".join(p.replace("/", "_") for p in packages)
    prefix = Path.home() / ".cache" / "forge" / "node" / key
    if not (prefix / "node_modules" / ".bin" / "eslint").exists():
        prefix.mkdir(parents=True, exist_ok=True)
        proc = run([npm, "install", "--silent", "--no-audit", "--no-fund", "--ignore-scripts",
                    "--prefix", str(prefix), *packages], prefix, work)  # fmt: skip
        if proc.returncode != 0:
            return None
    return prefix


def project_config(root: Path, path: str) -> Path | None:
    """The nearest ``tsconfig.json`` or ``jsconfig.json`` above a file, inside the tree."""
    current = (root / path).parent
    while current == root or root in current.parents:
        for name in _CONFIGS:
            if (current / name).is_file():
                return current / name
        if current == root:
            return None
        current = current.parent
    return None


def is_generated(path: str) -> bool:
    return path.endswith(_GENERATED)


class JavaScriptRunner(TypeScriptRunner):
    language = "javascript"

    def run(
        self, root: Path, files: list[str], standards: Standards, work: Path,
        allow_exec: bool = False,
    ) -> RunResult:  # fmt: skip
        result = RunResult()
        result.checks_not_supported = sorted(set(standards.checks) - _SUPPORTED)
        files = [f for f in files if not is_generated(f)]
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
        name = f"forge-eslint-js.{hashlib.sha256(config.encode()).hexdigest()[:12]}.config.mjs"
        (prefix / name).write_text(config, encoding="utf-8")
        result.tool_versions.update({
            "typescript": _version(prefix, "typescript"),
            "eslint": _version(prefix, "eslint"),
            "globals": _version(prefix, "globals"),
            "prettier": _version(prefix, "prettier"),
        })  # fmt: skip
        projects: dict[Path | None, list[str]] = {}
        for path in files:
            projects.setdefault(project_config(root, path), []).append(path)
        for config_file, members in sorted(projects.items(), key=lambda kv: str(kv[0] or "")):
            project = root if config_file is None else config_file.parent
            self._dependencies(project, work)
            local = [rel(project, str(root / p)) for p in members]
            if "typecheck" in wanted:
                self._check_js(bin_dir, config_file, project, root, local, result, work)
            if "lint" in wanted:
                self._eslint(bin_dir, prefix / name, project, root, local, result, work)
            if "format" in wanted:
                self._prettier(bin_dir, project, root, local, result, work)
        return result

    def _check_js(
        self, bin_dir: Path, config: Path | None, project: Path, root: Path, files: list[str],
        result: RunResult, work: Path,
    ) -> None:  # fmt: skip
        args = [str(bin_dir / "tsc"), "--noEmit", "--pretty", "false", "--allowJs", "--checkJs"]
        args += ["-p", config.name] if config is not None else [*_NO_CONFIG, *files]
        proc = run(args, project, work)
        findings, problems = _tsc_output(proc.stdout, project, root)
        # As for TypeScript: a crash, a project-level error or a non-zero exit with nothing
        # tsc-shaped said means the files weren't type checked.
        if proc.returncode != 0 and (proc.returncode not in (1, 2) or problems or not findings):
            why = "\n".join(problems) or (proc.stderr or proc.stdout).strip()
            _failed(result, "typecheck", why or f"tsc exited {proc.returncode}")
            return
        if "typecheck" not in result.checks_run:
            result.checks_run.append("typecheck")
        result.findings += [f for f in findings if not _is_typescript(f)]


def _is_typescript(finding: Finding) -> bool:
    """A diagnostic in a TypeScript file: the TypeScript runner reports it."""
    return finding.path.endswith(_TS_SUFFIXES)
