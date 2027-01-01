"""Harbor owns the agent sandbox. Only Forge sees the reference tests and scores."""

import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from forge import gitutil, suite_mine

PROVIDERS = {
    "codex": ("OPENAI_API_KEY", "api.openai.com"),
    "claude-code": ("ANTHROPIC_API_KEY", "api.anthropic.com"),
    "gemini-cli": ("GEMINI_API_KEY", "generativelanguage.googleapis.com"),
}
IMAGE = "forge-bench-py312:1"
# A Claude plan sign-in from `claude setup-token`. Claude Code prefers an API key when both
# are set, so a plan run passes only this token and Harbor's CLAUDE_FORCE_OAUTH switch.
PLAN_TOKEN = "CLAUDE_CODE_OAUTH_TOKEN"  # noqa: S105 - variable name, not a secret
# Claude Code's messages for a plan's usage limits (code.claude.com/docs/en/errors).
PLAN_LIMIT = re.compile(
    r"You(?:'|\u2019)ve hit your [\w ]*limit"
    r"|Usage limit reached|Usage credits (?:ran out|required)",
    re.IGNORECASE,
)
REDACTED = b"[redacted]"


def credential(agent: str, auth: str = "api-key") -> str:
    """The one environment variable that authenticates a provider agent."""
    if auth == "plan":
        if agent != "claude-code":
            raise ValueError("--claude-auth plan covers claude-code only")
        return PLAN_TOKEN
    return PROVIDERS[agent][0]


def preflight(image: str, execute: bool) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._/@:-]*", image):
        raise ValueError("invalid Docker image")
    if execute:
        version = subprocess.check_output(["harbor", "--version"], text=True)
        if "0.31.0" not in version:
            raise ValueError("install forge-pr[bench] for Harbor 0.31.0")
        subprocess.run(["docker", "compose", "version"], check=True, stdout=subprocess.DEVNULL)
    endpoint = (
        os.environ.get("DOCKER_HOST")
        or subprocess.check_output(
            ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], text=True
        ).strip()
    )
    if not endpoint.startswith("unix://") or os.environ.get("DOCKER_CONTEXT"):
        raise ValueError("select a local Unix Docker socket without DOCKER_CONTEXT")
    if image == IMAGE:
        recipe = (
            "FROM python:3.12-bookworm\nRUN pip install pytest==8.4.2\n"
            "RUN useradd -m -u 10001 worker\n"
        )
        subprocess.run(
            ["docker", "build", "-t", image, "-"],
            input=recipe,
            text=True,
            stdout=subprocess.DEVNULL,
            check=True,
        )
    return subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", image], text=True
    ).strip()


def test_tree(image: str, command: str, tree: Path) -> int:
    # Each repetition gets a fresh writable copy, never the caller's checkout.
    with tempfile.TemporaryDirectory() as tmp:
        mount = Path(tmp) / "tree"
        shutil.copytree(tree, mount)
        mount.chmod(0o755)
        args = [
            "docker",
            "run",
            "--rm",
            "--network=none",
            "--cap-drop=ALL",
            "--user=10001",
            "--security-opt=no-new-privileges",
            "--pids-limit=256",
            "--memory=2g",
            "--mount",
            f"type=bind,source={mount},target=/src,readonly",
            image,
            "sh",
            "-ec",
            'd=$(mktemp -d); cp -R /src/. "$d"; cd "$d"; '
            'export PYTHONPATH="$d:$d/src" HOME="$d"; exec timeout 300 ' + command,
        ]
        status = subprocess.run(args, stdout=subprocess.DEVNULL, timeout=340).returncode
        if status not in (0, 1, 2, 5):
            raise ValueError(f"test infrastructure failure (exit {status})")
        return status


def task(repo: Path, case: suite_mine.Candidate, path: Path, agent: str, image: str) -> None:
    env = path / "environment"
    (path / "tests").mkdir(parents=True, exist_ok=True)
    (path / "tests/test.sh").write_text("#!/bin/sh\n# Only Forge grades.\nexit 1\n")
    gitutil.export_tree(repo, case.parent, env / "base")
    (path / "instruction.md").write_text(case.message + "\n")
    network = 'network_mode = "no-network"'
    if agent in PROVIDERS:
        network = 'network_mode = "allowlist"\nallowed_hosts = ' + json.dumps([PROVIDERS[agent][1]])
    (path / "task.toml").write_text(
        'schema_version = "1.4"\nartifacts = ["/app"]\n[environment]\n'
        'workdir = "/app"\n[agent]\nuser = "worker"\ntimeout_sec = 1200\n' + network + "\n"
    )
    (env / "Dockerfile").write_text(
        f"FROM {image}\nWORKDIR /app\n"
        "COPY --chown=10001:10001 base/ /app/\n"
        "RUN chown 10001:10001 /app\n"
    )
    if agent == "oracle":
        solution = path / "solution"
        solution.mkdir()
        patch = subprocess.check_output(
            [
                "git",
                "-C",
                str(repo),
                "diff",
                "--binary",
                case.parent,
                case.sha,
                "--",
                *[gitutil.literal_pathspec(p) for p in case.code],
            ]
        )
        (solution / "reference.patch").write_bytes(patch)
        (solution / "solve.sh").write_text(
            "#!/bin/sh\nset -eu\ncd /app\ngit apply /solution/reference.patch\n"
        )


def execute(path: Path, agent: str, model: str, auth: str = "api-key") -> Path:
    cmd = [
        "harbor",
        "run",
        "--path",
        str(path),
        "--agent",
        agent,
        "--env",
        "docker",
        "--disable-verification",
        "--jobs-dir",
        str(path.parent),
        "--job-name",
        "job",
        "--quiet",
    ]
    keys = ["HOME", "PATH", "DOCKER_HOST", "XDG_RUNTIME_DIR", "DOCKER_CONFIG"]
    if agent in PROVIDERS:
        cmd.extend(["--model", model])
        keys.append(credential(agent, auth))
    env = {k: os.environ[k] for k in keys if k in os.environ}
    if agent in PROVIDERS and auth == "plan":
        env["CLAUDE_FORCE_OAUTH"] = "1"
    subprocess.run(
        cmd,
        cwd=path.parent,
        env=env,
        check=True,
        stdout=subprocess.DEVNULL,
    )
    files = list((path.parent / "job").glob("*/result.json"))
    if len(files) != 1:
        raise ValueError("expected one Harbor trial")
    return files[0].parent


def plan_limit(trial: Path) -> bool:
    """Whether the agent stopped at the plan's usage limit rather than failing the task."""
    row = json.loads((trial / "result.json").read_text())
    return bool(PLAN_LIMIT.search(json.dumps(row.get("exception_info"), ensure_ascii=False)))


def scrub(folder: Path, secret: str | None) -> list[str]:
    """Replace a credential wherever Harbor or the agent wrote it. Returns the files changed.

    Harbor already scrubs its trial directory. This second pass covers everything Forge
    keeps, including the workspace that becomes the graded tree.
    """
    if not secret or len(secret) < 16:
        return []
    needle = secret.encode()
    changed = []
    for entry in sorted(folder.rglob("*")):
        if entry.is_symlink() or not entry.is_file():
            continue
        data = entry.read_bytes()
        if needle in data:
            entry.write_bytes(data.replace(needle, REDACTED))
            changed.append(entry.relative_to(folder).as_posix())
    return changed


def collect(trial: Path) -> tuple[Path, dict[str, Any]]:
    row = json.loads((trial / "result.json").read_text())
    if row.get("exception_info") or not row.get("id"):
        raise ValueError("failed or unidentified Harbor trial")
    artifacts = trial / "artifacts"
    manifest = json.loads((artifacts / "manifest.json").read_text())
    if not any(
        x.get("source") == "/app"
        and x.get("destination") == "artifacts/app"
        and x.get("status") == "ok"
        and x.get("type") == "directory"
        for x in manifest
    ):
        raise ValueError("missing complete workspace artifact")
    workspace = artifacts / "app"
    if artifacts.is_symlink() or workspace.is_symlink() or not workspace.is_dir():
        raise ValueError("invalid workspace")
    for entry in workspace.rglob("*"):
        if (
            entry.is_symlink()
            or not (entry.is_dir() or entry.is_file())
            or entry.name.lower() == ".git"
        ):
            raise ValueError("workspace contains a link, special file or Git metadata")
    return workspace, row


def duration(row: dict[str, Any]) -> float | None:
    timing = row.get("agent_execution") or {}
    if timing.get("started_at") and timing.get("finished_at"):
        end = datetime.fromisoformat(timing["finished_at"])
        return (end - datetime.fromisoformat(timing["started_at"])).total_seconds()
    return None
