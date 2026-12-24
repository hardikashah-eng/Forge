"""Shared plumbing for the language runners: a minimal environment, tool lookup, versions,
and syntax errors from the code model when a compiler can't be used."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from forge import codemodel
from forge.findings import Finding

# Only what tools need to find themselves and reach package registries through a proxy.
# Tokens, credentials and anything else in the caller's environment never reach them.
_PASS_THROUGH = (
    "PATH", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS", "REQUESTS_CA_BUNDLE",
    "GOPROXY", "GOSUMDB", "GOFLAGS", "RUSTUP_HOME", "CARGO_HOME", "RUSTUP_TOOLCHAIN",
)  # fmt: skip


def env(work: Path, **extra: str) -> dict[str, str]:
    home = work / "home"
    home.mkdir(parents=True, exist_ok=True)
    base = {k: v for k in _PASS_THROUGH if (v := os.environ.get(k))}
    base.update({"HOME": str(home), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"})
    if "CARGO_HOME" not in base and (Path.home() / ".cargo").is_dir():
        base["CARGO_HOME"] = str(Path.home() / ".cargo")
    if "RUSTUP_HOME" not in base and (Path.home() / ".rustup").is_dir():
        base["RUSTUP_HOME"] = str(Path.home() / ".rustup")
    base.update(extra)
    return base


def run(
    cmd: list[str],
    cwd: Path,
    work: Path,
    extra: dict[str, str] | None = None,
    timeout: int = 900,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        env=env(work, **(extra or {})),
        timeout=timeout,
    )


def which(*candidates: str) -> str | None:
    for name in candidates:
        found = shutil.which(name)
        if found:
            return found
    return None


def version_of(cmd: list[str], cwd: Path, work: Path) -> str:
    try:
        proc = run(cmd, cwd, work, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    match = re.search(r"\d+\.\d+(?:\.\d+)?", proc.stdout + proc.stderr)
    return match.group(0) if match else "unknown"


def rel(root: Path, path: str) -> str:
    candidate = Path(path)
    if candidate.is_absolute():
        try:
            return candidate.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            return candidate.as_posix()
    return candidate.as_posix().removeprefix("./")


def syntax_findings(root: Path, files: list[str]) -> list[Finding]:
    """Syntax errors found by the code model's parser, for when a compiler can't run."""
    import tree_sitter as ts

    out: list[Finding] = []
    for path in files:
        language = codemodel.language_of(path)
        if language in (None, "python"):
            continue
        try:
            text = (root / path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        parser = codemodel._parser(codemodel.LANGS[language].grammar)  # noqa: SLF001
        tree = parser.parse(text.encode())
        stack: list[ts.Node] = [tree.root_node]
        while stack:  # depth-first in source order, so the first error in the file is found
            node = stack.pop()
            if node.type == "ERROR" or node.is_missing:
                line = node.start_point[0] + 1
                # tree-sitter rows end only at "\n"; splitlines() also splits at \f, \u2028...
                lines = text.split("\n")
                out.append(
                    Finding(kind="type", tool="tree-sitter", code="syntax-error", path=path,
                            line=line, message="syntax error",
                            snippet=lines[line - 1].strip() if line <= len(lines) else "")
                )  # fmt: skip
                break
            stack.extend(reversed(node.children))
    return out


def version_matches(pin: str, actual: str) -> bool:
    """A pin matches an installed version equal to it or starting with it plus a dot."""
    return actual == pin or actual.startswith(pin + ".")
