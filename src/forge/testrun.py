"""Trusted test evidence: run a PR's tests in a way the PR (or its agent) can't steer.

What makes the evidence trustworthy:

- **Trusted test definitions.** The PR's code runs with the *target branch's* version of
  every test file and test-runner config file (conftest.py, jest.config.*, …). A test
  the PR weakened, skipped or deleted runs in its original form; a runner config the PR
  changed or added is ignored. Tests the PR adds also run, and are labelled as such.
- **Trusted commands.** Setup and test commands come from the standards on the policy
  revision, never from the PR's CI files.
- **Isolation.** With ``sandbox_user``, everything runs as an unprivileged user with an
  empty environment (no tokens or secrets). The report directory is read back by Forge
  after every process of that user has been killed, so nothing left running can rewrite
  it. Without it the evidence is marked ``isolation: none`` and the gate treats it as
  untrusted. With a network policy (``forge.netiso``), the tests also run with no network
  and setup reaches only package indexes; what was in force is recorded as ``sandbox``.
- **Base comparison.** The same is done at the merge base, so only failures the PR
  introduces are charged.
- **Cross-checks.** The report is compared with what Forge sees from outside the sandbox
  (``forge.crosscheck``): the exit status, the report file itself, and the tests the
  source defines.

What it can't rule out: the PR's own product code runs inside the test process, so code
written to detect the test harness can still cheat. That is a review question;
``docs/trust-model.md`` lists it as a residual risk.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET  # noqa: S405 - parses reports Forge's own run wrote
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from forge import __version__, codemodel, crosscheck, globs, netiso
from forge.standards import Standards

Outcome = Literal["passed", "failed", "skipped"]
Isolation = Literal["user", "none"]

# Test-runner configuration that always comes from the target branch.
RUNNER_CONFIG = [
    "conftest.py", "**/conftest.py", "pytest.ini", "jest.config.*", "**/jest.config.*",
    "vitest.config.*", "**/vitest.config.*", ".mocharc.*", "CTestCustom.cmake",
    "**/CTestCustom.cmake",
]  # fmt: skip

DEFAULTS: dict[str, tuple[list[str], str]] = {
    "pytest": (
        [
            "python -m venv --system-site-packages .forge-venv",
            "if [ -f pyproject.toml ] || [ -f setup.py ]; then "
            '.forge-venv/bin/python -m pip install -q -e ".[dev]" '
            "|| .forge-venv/bin/python -m pip install -q -e .; fi",
            '.forge-venv/bin/python -c "import pytest" '
            "|| .forge-venv/bin/python -m pip install -q pytest",
        ],
        ".forge-venv/bin/python -m pytest -p no:cacheprovider -o addopts= -q "
        "--junitxml={report}/junit.xml",
    ),
    # Dependencies are fetched in setup, because the tests themselves run with no network.
    "go-test": (
        ["if [ -f go.mod ]; then go mod download; fi"],
        "go test -count=1 -json ./... > {report}/go.json",
    ),
    "cargo-test": (
        ["if [ -f Cargo.toml ]; then cargo fetch; fi"],
        "cargo test --no-fail-fast > {report}/cargo.txt 2>&1",
    ),
    "jest": (
        ["npm ci || npm install"],
        "npx --no-install jest --ci --json --outputFile={report}/jest.json",
    ),
    "vitest": (
        ["npm ci || npm install"],
        "npx --no-install vitest run --reporter=junit --outputFile={report}/junit.xml",
    ),
    "ctest": (
        ["cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug", "cmake --build build -j 2"],
        "ctest --test-dir build --output-junit {report}/ctest.xml",
    ),
}
REPORT_FILES = {
    "pytest": "junit.xml", "vitest": "junit.xml", "ctest": "ctest.xml",
    "go-test": "go.json", "cargo-test": "cargo.txt", "jest": "jest.json",
}  # fmt: skip
_DEFAULT_TOOL = {"python": "pytest", "go": "go-test", "rust": "cargo-test", "cpp": "ctest"}


class TestOutcome(BaseModel):
    """One test's result, by its normalized name."""

    name: str  # normalized, comparable with forge.codemodel test names
    outcome: Outcome
    # Where the runner says the test lives (JUnit classname, Go package, Cargo test binary
    # and module, Jest test file). Names drop it, so two ``test_parse`` in different files
    # share a name; the scope tells them apart. None: the report doesn't say.
    scope: str | None = None

    @property
    def key(self) -> tuple[str, str]:
        """The test's identity within one run: its scope and its name."""
        return (self.scope or "", self.name)


class Run(BaseModel):
    """One language's test run on one tree (base or head), as recorded evidence."""

    language: str
    tree: Literal["base", "head"]
    tool: str | None
    commands: list[str]
    isolation: Isolation
    ran: bool
    exit_code: int | None = None
    error: str | None = None
    results: list[TestOutcome] = Field(default_factory=list)
    trusted_tests: list[str] = Field(default_factory=list)  # test names from the base
    edited_tests: list[str] = Field(default_factory=list)  # in trusted files the PR edited
    restored: list[str] = Field(default_factory=list)  # files taken from the target branch
    ignored: list[str] = Field(default_factory=list)  # PR-only runner config left out
    problems: list[crosscheck.Problem] = Field(default_factory=list)  # report vs reality
    new_tests_not_run: list[str] = Field(default_factory=list)  # added by the PR, no result
    report_sha256: str | None = None  # of the raw report the results were read from
    seconds: float = 0
    sandbox: netiso.SandboxRecord | None = None  # network isolation in force; None: legacy


class Evidence(BaseModel):
    """All test runs for one PR: what the gate's tests job hands to the scorer."""

    forge_version: str = __version__
    base: str
    head: str
    policy_revision: str
    runs: list[Run]
    fingerprint: str = ""
    planned_shards: list[str] | None = None  # legacy receipts omit the plan

    def shard_errors(self) -> list[str]:
        """Validate paired runner shards before the scorer consumes any results."""
        if self.planned_shards is None:
            return []
        planned = self.planned_shards
        if not planned or sorted(set(planned)) != planned:
            return ["invalid trusted shard plan"]
        expected = {(language, tree) for language in planned for tree in ("base", "head")}
        actual = [(run.language, run.tree) for run in self.runs]
        errors = []
        if len(set(actual)) != len(actual) or set(actual) - expected:
            errors.append("duplicate or unexpected trusted shard")
        for language, tree in sorted(expected - set(actual)):
            errors.append(f"missing trusted shard: {language}/{tree}")
        for run in self.runs:
            if not run.ran or run.exit_code == 124:
                errors.append(f"incomplete trusted shard: {run.language}/{run.tree}")
        return errors

    def seal(self) -> Evidence:
        """Return a copy with the fingerprint of its contents (timings excluded).

        The raw report holds timings too, so its hash is recorded but not sealed.
        """
        payload = self.model_dump(mode="json", exclude={"fingerprint"})
        if self.planned_shards is None:
            payload.pop("planned_shards", None)  # preserve legacy fingerprints
        for run in payload["runs"]:
            for varies in ("seconds", "report_sha256"):  # not part of the evidence's identity
                run.pop(varies, None)
            if run.get("sandbox") is None:  # evidence from before the record seals as before
                run.pop("sandbox", None)
            else:
                for seen in ("hosts_contacted", "hosts_denied"):  # observations, not config
                    run["sandbox"].pop(seen, None)
            for result in run["results"]:
                if result.get("scope") is None:  # evidence from before scopes seals as before
                    result.pop("scope", None)
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return self.model_copy(update={"fingerprint": digest})

    def runs_for(self, language: str) -> tuple[Run | None, Run | None]:
        """The (base, head) runs for a language; either may be missing."""
        base = next((r for r in self.runs if r.language == language and r.tree == "base"), None)
        head = next((r for r in self.runs if r.language == language and r.tree == "head"), None)
        return base, head


# ── names ───────────────────────────────────────────────────────────────────────────


def normalize(name: str) -> str:
    """One spelling for a test name across runners and the code model."""
    name = re.sub(r"\[.*\]$", "", name.strip())  # pytest parameters
    name = name.split("/")[0] if re.match(r"^(Test|Fuzz)\w*/", name) else name  # go subtests
    name = name.replace(" > ", " › ")  # vitest vs jest separators
    return name.split("::")[-1]  # rust module paths


def _enclosing_classes(classname: str) -> list[str]:
    """The Test classes around the innermost one in a JUnit ``classname``, outermost first.

    pytest writes the module's dotted path, then each class, innermost last
    (``tests.test_a.TestOuter.TestInner``); the code model names that test
    ``TestOuter.TestInner.test_x``. The first part is the module, never a class.
    """
    found: list[str] = []
    for part in reversed(classname.split(".")[1:-1]):
        if not part.startswith("Test"):
            break
        found.insert(0, part)
    return found


# ── preparing the tree ──────────────────────────────────────────────────────────────


def _files(root: Path) -> list[str]:
    return sorted(
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.relative_to(root).parts
    )


def _through_link(root: Path, rel: str) -> bool:
    """Whether ``root / rel``, or a directory on the way to it, is a symlink."""
    path = root
    for part in Path(rel).parts:
        path = path / part
        if path.is_symlink():
            return True
    return False


def _runner_config_under(src: str, dest: Path, root: Path) -> Callable[[str, list[str]], set[str]]:
    """A copytree filter for copying ``src`` to ``dest`` that leaves out runner config.

    The PR's own runner config never runs (the base's is restored on its own), so a copy
    made while restoring mustn't bring any back under a new path.
    """

    def ignore(directory: str, names: list[str]) -> set[str]:
        under = dest / os.path.relpath(directory, src)
        rels = {n: (under / n).relative_to(root).as_posix() for n in names}
        return {n for n, r in rels.items() if globs.match_any(r, RUNNER_CONFIG)}

    return ignore


def _restore(src: Path, root: Path, rel: str) -> None:
    """Put ``src`` at ``root / rel`` as a regular file, never writing through a symlink.

    A PR can turn a trusted file, or a directory above it, into a symlink to another file
    in the tree. Copying through the link would write the base content into that other
    file and leave the trusted path showing whatever the link's target ends up holding.
    A linked directory becomes a real one holding a copy of what the link showed (left
    empty when the link shows one of its own ancestors, which would copy forever).
    """
    real_root = os.path.realpath(root)
    path = root
    for part in Path(rel).parent.parts:
        path = path / part
        if path.is_symlink():
            shown = os.path.realpath(path)
            path.unlink()
            inside = os.path.commonpath([shown, real_root]) == real_root
            parent = os.path.realpath(path.parent)
            loops = os.path.commonpath([shown, parent]) == shown  # it shows its own ancestor
            if inside and not loops and os.path.isdir(shown):
                shutil.copytree(
                    shown, path, symlinks=True, ignore=_runner_config_under(shown, path, root)
                )
        path.mkdir(exist_ok=True)
    target = root / rel
    if target.is_symlink() or (target.exists() and not target.is_dir()):
        target.unlink()
    elif target.is_dir():
        shutil.rmtree(target)
    shutil.copy2(src, target)


def prepare(
    base_tree: Path, head_tree: Path, dest: Path, standards: Standards
) -> tuple[list[str], list[str]]:
    """Copy the head tree to ``dest`` with trusted tests and runner config from the base.

    Returns (files restored from the base, PR-only runner config files left out).
    """
    shutil.copytree(head_tree, dest, symlinks=True)
    trusted = standards.tests.trusted_paths()
    restored: list[str] = []
    for rel in _files(base_tree):
        if (
            standards.covers(rel)
            and globs.match_any(rel, trusted)
            or globs.match_any(rel, RUNNER_CONFIG)
        ):
            target = dest / rel
            if (
                _through_link(dest, rel)
                or not target.is_file()
                or target.read_bytes() != (base_tree / rel).read_bytes()
            ):
                _restore(base_tree / rel, dest, rel)
                restored.append(rel)
    ignored = [
        rel
        for rel in _files(head_tree)
        if globs.match_any(rel, RUNNER_CONFIG) and not (base_tree / rel).is_file()
    ]
    for rel in ignored:
        (dest / rel).unlink()
    return sorted(restored), ignored


def tests_in(base_tree: Path, files: list[str]) -> list[str]:
    """Names of the tests defined in these base-tree files."""
    names: set[str] = set()
    for rel in files:
        path = base_tree / rel
        module = codemodel.parse(rel, path.read_text(errors="replace")) if path.is_file() else None
        if module is not None:
            names |= {normalize(t.report_name or t.name) for t in module.tests}
    return sorted(names)


def trusted_tests(base_tree: Path, standards: Standards) -> list[str]:
    """Names of the tests the target branch defines (skipped tests excluded)."""
    names: set[str] = set()
    trusted = standards.tests.trusted_paths()
    for rel in _files(base_tree):
        if not standards.covers(rel):
            continue
        if not (globs.match_any(rel, trusted) or globs.match_any(rel, standards.tests.paths)):
            continue
        module = codemodel.parse(rel, (base_tree / rel).read_text(errors="replace"))
        if module is not None:
            names |= {normalize(t.report_name or t.name) for t in module.tests if not t.skipped}
    return sorted(names)


def detect_tool(tree: Path, language: str, standards: Standards) -> str | None:
    """The test runner for a language: from the standards, else from the tree."""
    if standards.tests.tool:
        return standards.tests.tool
    if language in ("typescript", "javascript"):
        package = tree / "package.json"
        text = package.read_text(errors="replace") if package.is_file() else ""
        return "vitest" if '"vitest"' in text else "jest" if '"jest"' in text else None
    return _DEFAULT_TOOL.get(language)


# ── running ─────────────────────────────────────────────────────────────────────────


class Sandbox:
    """Runs shell commands in a tree, as an unprivileged user when one is given.

    With a ``network`` policy (``forge tests run`` always passes one) every command is
    hardened: it starts in a private network namespace (no network for the tests, package
    indexes only for setup), with an allowlisted environment that can't carry secrets,
    no inherited file descriptors, stdin from ``/dev/null`` and a private ``TMPDIR``.
    Without one, commands run as before, with the host's network; ``forge.qualify`` still
    runs the agent itself that way (it needs its model provider), but not its hidden checks.
    """

    def __init__(
        self, user: str | None, timeout: int, network: netiso.NetworkPolicy | None = None
    ) -> None:
        self.user = user
        self.timeout = timeout
        self.network = network
        self.method: netiso.Method = "none"
        self.prefix: list[str] = []
        self.note: str | None = None
        self.refused: str | None = None  # set when the policy says not to run at all
        self.degraded = False  # ran with less isolation than asked: evidence untrusted
        self.hosts: list[str] = []
        self.contacted: set[str] = set()
        self.denied: set[str] = set()
        self.connect: netiso.Connector = netiso.connect_public  # tests swap in a fake
        if network is not None:
            self._choose(network)

    def _choose(self, network: netiso.NetworkPolicy) -> None:
        if network.tests == "open" and network.setup == "open":
            return  # nothing to isolate: the legacy behaviour, chosen explicitly
        found = netiso.probe(self.user)
        if found is not None:
            self.method, self.prefix = found
            return
        fallback = network.fallback
        if fallback == "auto":
            fallback = "refuse" if self.user else "warn"
        if fallback == "refuse":
            self.refused = (
                "no network isolation is available here (unshare and bwrap failed or are "
                "missing), so the PR's code was not run; pass --network-fallback warn to "
                "run it anyway as untrusted evidence"
            )
        else:
            self.degraded = True
            self.note = "no network isolation was available: ran with the network open"
            print(f"forge: warning: {self.note}; the evidence is untrusted", file=sys.stderr)

    @property
    def isolation(self) -> Isolation:
        """'user' when commands run as the sandbox user, else 'none' (untrusted)."""
        return "user" if self.user and not self.degraded else "none"

    def begin(self, tool: str | None) -> None:
        """Start a run with ``tool``'s package indexes as setup's allowlist."""
        allow = self.network is not None and self.network.setup == "allowlist"
        self.hosts = netiso.setup_hosts(tool, self.network) if self.network and allow else []
        self.contacted, self.denied = set(), set()

    def record(self) -> netiso.SandboxRecord | None:
        """The isolation in force for the current run, for the evidence."""
        if self.network is None:
            return None
        isolated = self.method != "none"
        tests: netiso.TestsNetwork = "none" if isolated and self.network.tests == "none" else "open"
        setup: netiso.SetupNetwork = self.network.setup if isolated else "open"
        return netiso.SandboxRecord(
            method=self.method, tests_network=tests, setup_network=setup,
            setup_hosts=self.hosts if setup == "allowlist" else [],
            loopback="private" if tests == "none" else "host", note=self.note,
            hosts_contacted=sorted(self.contacted), hosts_denied=sorted(self.denied),
        )  # fmt: skip

    def _env(self, home: Path) -> dict[str, str]:
        keep = {"PATH", "LANG", "LC_ALL", "RUSTUP_HOME", "GOROOT", "JAVA_HOME"}
        env = {k: v for k, v in os.environ.items() if k in keep}
        env.update(HOME=str(home), CI="true", GOFLAGS="-mod=mod", GOPATH=str(home / "go"),
                   CARGO_HOME=str(home / "cargo"), npm_config_cache=str(home / "npm"))  # fmt: skip
        cargo_bin = Path(os.environ.get("CARGO_HOME", Path.home() / ".cargo")) / "bin"
        env["PATH"] = f"{env.get('PATH', '')}:{cargo_bin}"
        if self.network is not None:
            tmp = str(home / ".tmp")
            env.update(TMPDIR=tmp, TMP=tmp, TEMP=tmp)
        return env

    def own(self, path: Path) -> None:
        """Hand a directory to the sandbox user."""
        if self.user:
            subprocess.run(["sudo", "-n", "chown", "-R", self.user, str(path)], check=True)

    def reclaim(self, path: Path) -> None:
        """Take a directory back from the sandbox user once its processes are gone."""
        if self.user:
            self.kill_all()
            subprocess.run(["sudo", "-n", "chown", "-R", str(os.getuid()), str(path)],
                           check=False)  # fmt: skip

    def kill_all(self) -> None:
        """Kill every process of the sandbox user."""
        if self.user:
            subprocess.run(["sudo", "-n", "pkill", "-KILL", "-u", self.user], check=False)

    def run(
        self,
        command: str,
        cwd: Path,
        home: Path,
        extra_env: dict[str, str] | None = None,
        log: Path | None = None,
        timeout: int | None = None,
        phase: Literal["setup", "tests"] = "tests",
    ) -> int:
        """Run one shell command; returns its exit code (124 on timeout).

        ``extra_env`` adds variables (a task, an API endpoint); ``log`` keeps the output.
        ``phase`` picks the network policy: setup may reach package indexes, tests none.
        """
        env = {**self._env(home), **(extra_env or {})}
        if self.network is not None:
            return self._run_hardened(command, cwd, env, log, timeout or self.timeout, phase)
        if self.user:
            assignments = [f"{k}={v}" for k, v in sorted(env.items())]
            args = ["sudo", "-n", "-u", self.user, "env", "-i", *assignments, "bash", "-c", command]
            env = {"PATH": os.environ.get("PATH", "")}
        else:
            args = ["bash", "-c", command]
        out = log.open("ab") if log else None
        try:
            proc = subprocess.run(
                args,
                cwd=cwd,
                env=env,
                timeout=timeout or self.timeout,
                check=False,
                stdout=out or subprocess.DEVNULL,
                stderr=subprocess.STDOUT if out else subprocess.DEVNULL,
            )
            return proc.returncode
        except subprocess.TimeoutExpired:
            return 124
        finally:
            if out:
                out.close()
            self.kill_all()  # nothing the PR started survives to touch the report

    def _run_hardened(
        self,
        command: str,
        cwd: Path,
        env: dict[str, str],
        log: Path | None,
        timeout: int,
        phase: Literal["setup", "tests"],
    ) -> int:
        assert self.network is not None  # noqa: S101 - only called with a policy
        if self.refused:
            return netiso.SHIM_FAILED
        env, _ = netiso.scrub(env)
        wanted = self.network.tests == "none" if phase == "tests" else self.network.setup != "open"
        isolate = wanted and self.method != "none"
        use_proxy = isolate and phase == "setup" and self.network.setup == "allowlist"
        if use_proxy:
            env.update(netiso.proxy_env())
        script = 'mkdir -p -m 700 -- "$TMPDIR" || exit 125\n' + command
        inner = ["env", "-i", *[f"{k}={v}" for k, v in sorted(env.items())], "bash", "-c", script]
        if self.user:
            inner = ["sudo", "-n", "-u", self.user, *inner]
        out = log.open("ab") if log else None
        with contextlib.ExitStack() as stack:
            proxy = (
                stack.enter_context(netiso.index_proxy(self.hosts, self.connect))
                if use_proxy
                else None
            )
            args = (
                netiso.shim_command(self.prefix, proxy.path if proxy else None, inner)
                if isolate
                else inner
            )
            try:
                proc = subprocess.run(  # noqa: S603 - Forge's own command line
                    args,
                    cwd=cwd,
                    env={"PATH": os.environ.get("PATH", "")},
                    stdin=subprocess.DEVNULL,
                    close_fds=True,
                    timeout=timeout,
                    check=False,
                    stdout=out or subprocess.DEVNULL,
                    stderr=subprocess.STDOUT if out else subprocess.DEVNULL,
                )
                return proc.returncode
            except subprocess.TimeoutExpired:
                return 124
            finally:
                if out:
                    out.close()
                self.kill_all()  # nothing the PR started survives to touch the report
                if proxy is not None:
                    self.contacted |= proxy.contacted
                    self.denied |= proxy.denied
        return 124  # unreachable; keeps mypy's return analysis simple


def run_tree(
    language: str,
    which: Literal["base", "head"],
    tree: Path,
    trusted: list[str],
    restored: list[str],
    ignored: list[str],
    standards: Standards,
    sandbox: Sandbox,
    work: Path,
) -> Run:
    """Set up and run one language's tests on one prepared tree, and read the report."""
    tool = detect_tool(tree, language, standards)
    sandbox.begin(tool)
    out = Run(language=language, tree=which, tool=tool, commands=[], isolation=sandbox.isolation,
              ran=False, trusted_tests=trusted, restored=restored, ignored=ignored,
              sandbox=sandbox.record())  # fmt: skip
    if sandbox.refused:
        out.error = sandbox.refused
        return out
    if tool is None or tool not in DEFAULTS:
        out.error = f"no test runner configured for {language}"
        return out
    setup, command = DEFAULTS[tool]
    setup = standards.tests.setup if standards.tests.setup is not None else setup
    command = standards.tests.run or command
    home = work / f"{language}-{which}-home"
    report = work / f"{language}-{which}-report"
    home.mkdir(parents=True)
    report.mkdir(parents=True)
    for path in (tree, home, report):
        sandbox.own(path)
    final = command.replace("{report}", str(report))
    out.commands = [*setup, final]
    started = time.monotonic()
    for step in setup:
        code = sandbox.run(step, tree, home, phase="setup")
        if code != 0:
            out.error, out.exit_code = f"setup failed ({code}): {step}", code
            out.seconds = round(time.monotonic() - started, 1)
            out.sandbox = sandbox.record()
            return out
    out.exit_code = sandbox.run(final, tree, home)
    out.seconds = round(time.monotonic() - started, 1)
    out.sandbox = sandbox.record()
    read_report(out, tool, report, root=tree)
    return out


def _jest_suite_failures(report_file: Path, root: Path | None = None) -> list[TestOutcome]:
    """Jest test files that failed without a failing test, each as one failed result.

    A file that fails to load (a syntax or import error) or whose ``beforeAll`` or
    ``afterAll`` throws is reported with status ``failed`` and no failing assertion, so
    its tests are simply absent. pytest's JUnit report lists such a module as an errored
    test case; this does the same for Jest, so the failure is charged like a test failure
    instead of disappearing. The result is named by the file's path inside ``root`` (the
    tree the run used), so base and head runs, which use different trees, name it alike.
    They are added only to a run in which some test ran: a run where every file failed
    still has no results, so it stays a check that couldn't run.
    """
    try:
        suites = json.loads(report_file.read_text(errors="replace"))["testResults"]
        failed = [
            s.get("name")
            for s in suites
            if s.get("status") == "failed"  # with a failing test, that test is in the results
            and not any(a.get("status") == "failed" for a in s.get("assertionResults") or [])
        ]
    except (OSError, ValueError, LookupError, TypeError, AttributeError):
        return []  # not a report _jest could read either
    return [TestOutcome(name=_jest_suite_name(n, root), outcome="failed") for n in failed]


def _no_test_ran(failed_files: list[TestOutcome]) -> str:
    """What the error of a run with no results adds when its test files failed."""
    if not failed_files:
        return ""
    names = ", ".join(r.name for r in failed_files[:5])
    return f": no test ran; {len(failed_files)} test file(s) failed: {names}"


def _jest_suite_name(name: object, root: Path | None) -> str:
    text = name if isinstance(name, str) and name else "(unnamed Jest suite)"
    if root is not None:
        with contextlib.suppress(OSError, ValueError):
            return Path(text).resolve().relative_to(root.resolve()).as_posix()
    return text


def read_report(out: Run, tool: str, report: Path, root: Path | None = None) -> None:
    """Fill in a finished run's results from its report, and cross-check them.

    ``root`` is the tree the run used; Jest suites that failed to load are named by
    their path inside it (see :func:`_jest_suite_failures`).
    """
    file = report / REPORT_FILES[tool]
    out.report_sha256, problem = crosscheck.digest(file)
    failed_files: list[TestOutcome] = []
    if problem is None:
        out.results = parse(tool, report)
        if tool == "jest":
            failed_files = _jest_suite_failures(file, root)
        problem = crosscheck.unchanged(file, out.report_sha256)
    out.ran = bool(out.results)
    if not out.ran:
        why = f": {problem.message}" if problem else ""
        out.error = f"the test run produced no results (exit {out.exit_code}){why}"
        out.error += _no_test_ran(failed_files)
        return
    out.results = sorted([*out.results, *failed_files], key=lambda r: (r.name, r.outcome))
    failed = sum(1 for r in out.results if r.outcome == "failed")
    status = crosscheck.exit_status(out.exit_code or 0, failed)
    out.problems = [p for p in (problem, status) if p is not None]


# ── reports ─────────────────────────────────────────────────────────────────────────


def _junit(path: Path, pytest_classes: bool = False) -> list[TestOutcome]:
    """A JUnit XML report. ``pytest_classes``: the report is pytest's, whose ``classname``
    is ``module.TestClass`` for a class-based test. Other runners put other things there
    (ctest the test's own name, vitest the file), so only pytest's names get the class."""
    if not path.is_file():
        return []
    try:
        root = ET.parse(path).getroot()  # noqa: S314 - written by the runner in Forge's run
    except ET.ParseError:
        return []
    out: list[TestOutcome] = []
    for case in root.iter("testcase"):
        name = case.get("name", "")
        classname = case.get("classname", "")
        last = classname.split(".")[-1] if classname else ""
        if pytest_classes and last.startswith("Test"):
            name = f"{last}.{name}"  # pytest class-based tests, as the code model names them
            name = ".".join([*_enclosing_classes(classname), name])  # and nested ones
        outcome: Outcome = "passed"
        if case.find("failure") is not None or case.find("error") is not None:
            outcome = "failed"
        elif case.find("skipped") is not None:
            outcome = "skipped"
        scope = case.get("classname") or case.get("file") or None
        out.append(TestOutcome(name=normalize(name), outcome=outcome, scope=scope))
    return out


def _go(path: Path) -> list[TestOutcome]:
    """A ``go test -json`` report: each test's result, and each package that failed alone.

    A package that failed with no failing test is added only to a run in which some test
    reported: a run with no results stays a check that couldn't run.
    """
    tests = _go_tests(path)
    return [*tests, *_go_package_failures(path)] if tests else tests


def _go_package_failures(path: Path) -> list[TestOutcome]:
    """Go packages that failed without a failing test, each as one failed result.

    ``go test -json`` reports a package whose test binary fails to build, whose setup
    fails, or whose binary exits non-zero after its tests passed (``TestMain``, a leak
    check) with a ``fail`` event that has no ``Test``. Its tests are then absent, or all
    passed, so without this the failure would disappear from the results. A package with
    a failing test is left out: that test is already in the results. The result is named
    ``package <import path>``, which the base and head runs share.
    """
    if not path.is_file():
        return []
    failed: set[str] = set()
    explained: set[str] = set()  # packages with a failing test (or subtest)
    for line in path.read_text(errors="replace").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict) or event.get("Action") != "fail":
            continue
        package = event.get("Package")
        if isinstance(package, str) and package:
            (explained if event.get("Test") else failed).add(package)
    return [TestOutcome(name=f"package {p}", outcome="failed") for p in sorted(failed - explained)]


def _go_tests(path: Path) -> list[TestOutcome]:
    if not path.is_file():
        return []
    final: dict[tuple[str, str], Outcome] = {}
    for line in path.read_text(errors="replace").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        test, action = event.get("Test"), event.get("Action")
        if not test or "/" in test:
            continue
        mapping: dict[str, Outcome] = {"pass": "passed", "fail": "failed", "skip": "skipped"}
        if action in mapping:
            final[(event.get("Package") or "", test)] = mapping[action]
    return [
        TestOutcome(name=normalize(test), outcome=v, scope=package or None)
        for (package, test), v in final.items()
    ]


_CARGO = re.compile(r"^test (\S+) \.\.\. (ok|FAILED|ignored)")
_CARGO_BINARY = re.compile(r"^\s*Running (.+?)(?: \(.*\))?\s*$")  # "Running tests/a.rs (…)"


def _cargo(path: Path) -> list[TestOutcome]:
    if not path.is_file():
        return []
    mapping: dict[str, Outcome] = {"ok": "passed", "FAILED": "failed", "ignored": "skipped"}
    out: list[TestOutcome] = []
    binary = ""  # each test binary's results follow its "Running" line
    for line in path.read_text(errors="replace").splitlines():
        if running := _CARGO_BINARY.match(line):
            binary = re.sub(r"-[0-9a-f]{16}$", "", running[1])  # old cargo: the hashed path
        elif m := _CARGO.match(line):
            module = m[1].rpartition("::")[0]
            scope = " ".join(part for part in (binary, module) if part) or None
            out.append(TestOutcome(name=normalize(m[1]), outcome=mapping[m[2]], scope=scope))
    return out


def _jest(path: Path) -> list[TestOutcome]:
    try:
        data = json.loads(path.read_text(errors="replace"))
    except (OSError, ValueError):
        return []
    mapping: dict[str, Outcome] = {"passed": "passed", "failed": "failed"}
    return [
        TestOutcome(
            name=normalize(" › ".join([*a.get("ancestorTitles", []), a.get("title", "")])),
            outcome=mapping.get(a.get("status", ""), "skipped"),
            scope=_jest_file(path, suite.get("name")),
        )
        for suite in data.get("testResults", [])
        for a in suite.get("assertionResults", [])
    ]


def _jest_file(report_file: Path, name: object) -> str | None:
    """A Jest suite's test file, relative to the tree the run used.

    Jest reports absolute paths, and the base and head runs use different trees, so only
    the path inside the tree identifies the file. The tree sits beside the report
    directory (``<language>-<base|head>-report`` beside ``<language>-<base|head>-tree``).
    None when the file isn't inside that tree.
    """
    if not isinstance(name, str) or not name:
        return None
    report_dir = report_file.parent
    if not report_dir.name.endswith("-report"):
        return None
    tree = report_dir.with_name(report_dir.name.removesuffix("-report") + "-tree")
    try:
        return Path(name).resolve().relative_to(tree.resolve()).as_posix()
    except (OSError, ValueError):
        return None


def parse(tool: str, report: Path) -> list[TestOutcome]:
    """Read a test runner's report from the report directory."""
    path = report / REPORT_FILES[tool]
    reader = {"go-test": _go, "cargo-test": _cargo, "jest": _jest}.get(tool)
    results = reader(path) if reader else _junit(path, pytest_classes=tool == "pytest")
    return sorted(results, key=lambda r: (r.name, r.outcome))


# ── whole PR ────────────────────────────────────────────────────────────────────────


def collect(
    base_tree: Path,
    head_tree: Path,
    languages: dict[str, Standards],
    shas: tuple[str, str, str],
    sandbox_user: str | None = None,
    timeout: int = 1800,
    network: netiso.NetworkPolicy | None = None,
) -> Evidence:
    """Run every language's tests at base and head and return sealed evidence.

    ``network`` hardens the run (see :class:`Sandbox`); None keeps the old behaviour.
    """
    base_sha, head_sha, policy_sha = shas
    sandbox = Sandbox(sandbox_user, timeout, network)
    runs: list[Run] = []
    with tempfile.TemporaryDirectory(prefix="forge-testrun-") as tmp:
        work = Path(tmp)
        if sandbox_user:
            work.chmod(0o755)
        for language, standards in sorted(languages.items()):
            trusted = trusted_tests(base_tree, standards)
            base_copy = work / f"{language}-base-tree"
            shutil.copytree(base_tree, base_copy, symlinks=True)
            runs.append(run_tree(language, "base", base_copy, trusted, [], [], standards,
                                 sandbox, work))  # fmt: skip
            head_copy = work / f"{language}-head-tree"
            restored, ignored = prepare(base_tree, head_tree, head_copy, standards)
            head_run = run_tree(language, "head", head_copy, trusted, restored, ignored,
                                standards, sandbox, work)  # fmt: skip
            head_run.edited_tests = tests_in(base_tree, restored)
            if head_run.ran:
                added = set(trusted_tests(head_tree, standards)) - set(trusted)
                reported = {r.name for r in head_run.results}
                head_run.new_tests_not_run = sorted(added - reported)
            runs.append(head_run)
        if sandbox_user:  # give the scratch space back so it can be removed
            subprocess.run(["sudo", "-n", "chown", "-R", f"{os.getuid()}", tmp], check=False)
    evidence = Evidence(base=base_sha, head=head_sha, policy_revision=policy_sha, runs=runs,
                        planned_shards=sorted(languages))  # fmt: skip
    return evidence.seal()


def load(path: Path) -> Evidence:
    """Read evidence from a file, refusing it if its fingerprint doesn't match."""
    evidence = Evidence.model_validate_json(path.read_text(encoding="utf-8"))
    if evidence.seal().fingerprint != evidence.fingerprint:
        raise ValueError(f"{path}: test evidence fingerprint doesn't match its contents")
    return evidence
