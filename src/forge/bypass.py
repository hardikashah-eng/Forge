"""Test bypass: changes that stop tests from running, or from failing the build, without
touching the tests themselves.

These are found by comparing the base and head versions of CI workflows, test-runner
configuration, build files and coverage settings. Nothing is executed. Each detector looks
for one well-known way to switch tests off:

- ``ci-test-removed``: a test command (pytest, go test, cargo test, npm test, jest,
  vitest, ctest, make test, bazel test, tox, nox) disappeared from a CI file;
- ``ci-test-ignored``: a test command now ignores failure (``|| true``, ``|| :``,
  ``|| exit 0``, ``|| echo``, ``; true``), a ``continue-on-error: true`` was added, or a
  job was disabled with ``if: false``;
- ``ci-tests-filtered``: a test command gained a filter that deselects tests (``-k "not``,
  ``--deselect``, ``--ignore``, ``-skip``, ``--skip``, ``--exclude``, ``-E``,
  ``--gtest_filter=-``, ``--testPathIgnorePatterns``);
- ``runner-excludes-tests``: test-runner config gained exclusions (pytest ``addopts`` with
  ``--ignore``/``--deselect``/``-k``/``-p no:``, ``collect_ignore``, Jest/Vitest
  ``testPathIgnorePatterns``/``exclude``/``passWithNoTests``, Cargo ``test = false``,
  CMake/CTest losing ``add_test``/``gtest_discover_tests``/``catch_discover_tests``);
- ``build-tag-hides-tests``: a Go ``_test.go`` file gained a ``//go:build`` constraint;
- ``coverage-threshold-lowered``: a coverage threshold went down (coverage.py
  ``fail_under``, ``--cov-fail-under``, Jest ``coverageThreshold``, Codecov ``target``,
  tarpaulin ``--fail-under``);
- ``gate-tampering``: a workflow could vouch for the PR instead of the gate. Forge's gate
  workflows were changed or deleted, or another workflow gained ``statuses: write`` or
  ``checks: write``, or names the gate's status (``Forge compliance gate``).
"""

from __future__ import annotations

import re
from pathlib import Path

from forge import globs
from forge.findings import Finding

CI_FILES = [
    ".github/workflows/*.yml", ".github/workflows/*.yaml", ".gitlab-ci.yml",
    "azure-pipelines.yml", "bitbucket-pipelines.yml", ".circleci/config.yml", "Jenkinsfile",
    "Makefile",
    "**/Makefile", "justfile", "tox.ini", "noxfile.py", "package.json", "**/package.json",
]  # fmt: skip
RUNNER_FILES = [
    "pyproject.toml", "**/pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini",
    "conftest.py", "**/conftest.py", "jest.config.*", "**/jest.config.*",
    "vitest.config.*", "**/vitest.config.*", "package.json", "**/package.json",
    "Cargo.toml", "**/Cargo.toml", "CMakeLists.txt", "**/CMakeLists.txt",
    "CTestCustom.cmake", "**/CTestCustom.cmake",
]  # fmt: skip
COVERAGE_FILES = [
    "pyproject.toml", ".coveragerc", "setup.cfg", "tox.ini", "codecov.yml", ".codecov.yml",
    "jest.config.*", "**/jest.config.*", "vitest.config.*", "package.json", "**/package.json",
    ".github/workflows/*.yml", ".github/workflows/*.yaml", ".tarpaulin.toml", "Makefile",
]  # fmt: skip

_TEST_CMD = re.compile(
    r"\b(pytest|py\.test|go\s+test|cargo\s+(?:test|nextest)|npm\s+(?:run\s+)?test|"
    r"yarn\s+test|pnpm\s+(?:run\s+)?test|jest|vitest|ctest|make\s+(?:test|check)|"
    r"bazel\s+test|tox|nox|unittest)\b"
)
# ``:`` is the shell's no-op; ``\b`` can't follow it (it isn't a word character), so it ends
# where the command does: at a space, ``;``, ``)``, a closing quote or the end of the line.
_IGNORE_FAILURE = re.compile(
    r"\|\|\s*(?:(?:true|exit\s+0)\b|:(?![\w:/.-]))|;\s*true\s*$|\|\|\s*echo\b"
)
_FILTERS = re.compile(
    r"(-k\s+['\"]?not\b|--deselect\b|--ignore(?:-glob)?\b|\s-skip\b|--skip\b|--exclude\b|"
    r"\s-E\s|--exclude-regex\b|--gtest_filter=-|--testPathIgnorePatterns\b|"
    r"--test-path-ignore-patterns\b)"
)
_RUNNER_EXCLUDES = re.compile(
    r"(addopts\s*=.*(--ignore|--deselect|-k\s|-p\s+no:)|collect_ignore(_glob)?\s*=|"
    r"pytest_collection_modifyitems|testPathIgnorePatterns|modulePathIgnorePatterns|"
    r"passWithNoTests|^\s*exclude\s*:|\"exclude\"\s*:|^\s*test\s*=\s*false|"
    r"CTEST_CUSTOM_TESTS_IGNORE|EXCLUDE_FROM_ALL)",
    re.M,
)
_TEST_REGISTRATION = re.compile(r"\b(add_test|gtest_discover_tests|catch_discover_tests)\s*\(")
_GO_BUILD_TAG = re.compile(r"^//go:build\s+.+$|^// \+build\s+.+$", re.M)
_COVERAGE = re.compile(
    r"(fail_under\s*=\s*|--cov-fail-under[= ]|--fail-under[= ]|\btarget:\s*|"
    r"\"?(?:branches|functions|lines|statements)\"?\s*:\s*)(\d+(?:\.\d+)?)%?"
)


GATE_FILES = {".github/workflows/forge-gate.yml", ".github/workflows/forge-request.yml"}
_STATUS_WRITE = re.compile(r"^\s*(statuses|checks)\s*:\s*write\b|write-all", re.M)
_GATE_NAME = "Forge compliance gate"


def _gate(path: str, before: str, after: str, deleted: bool) -> list[Finding]:
    if not path.startswith(".github/workflows/"):
        return []
    if path in GATE_FILES:
        if before == after:
            return []
        what = "deleted" if deleted else ("added" if not before else "changed")
        return [_finding("gate-tampering", path, 0, f"the Forge gate workflow was {what}")]
    out: list[Finding] = []
    gained = len(_STATUS_WRITE.findall(after)) > len(_STATUS_WRITE.findall(before))
    if gained:
        match = _STATUS_WRITE.search(after)
        line = after[: match.start()].count("\n") + 1 if match else 0
        out.append(_finding("gate-tampering", path, line,
                            "a workflow can now write commit statuses or checks, so it could "
                            "report the gate as passed"))  # fmt: skip
    if _GATE_NAME in after and _GATE_NAME not in before:
        out.append(_finding("gate-tampering", path, _line_of(after, _GATE_NAME),
                            f"a workflow other than the gate names '{_GATE_NAME}'"))  # fmt: skip
    return out


def _read(root: Path, path: str) -> str:
    try:
        return (root / path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _finding(code: str, path: str, line: int, message: str, snippet: str = "") -> Finding:
    return Finding(
        kind="integrity",
        tool="forge-bypass",
        code=code,
        path=path,
        line=line,
        message=message,
        snippet=snippet,
        tier="defect",
    )


def _line_of(text: str, needle: str) -> int:
    for number, line in enumerate(text.splitlines(), start=1):
        if needle in line:
            return number
    return 0


def _test_lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if _TEST_CMD.search(line)]


def _ci(path: str, before: str, after: str) -> list[Finding]:
    out: list[Finding] = []
    old, new = _test_lines(before), _test_lines(after)
    remaining = list(new)
    for line in old:
        # a command that still exists, possibly edited, is matched by its test runner
        runner = _TEST_CMD.search(line)
        same = next((n for n in remaining if n == line), None)
        if same is None and runner is not None:
            same = next((n for n in remaining if runner.group(1) in n), None)
        if same is None:
            out.append(_finding("ci-test-removed", path, 0, f"test command removed: {line}", line))
            continue
        remaining.remove(same)
        if _IGNORE_FAILURE.search(same) and not _IGNORE_FAILURE.search(line):
            out.append(_finding("ci-test-ignored", path, _line_of(after, same),
                                f"test failures are now ignored: {same}", same))  # fmt: skip
        if _FILTERS.search(same) and not _FILTERS.search(line):
            out.append(_finding("ci-tests-filtered", path, _line_of(after, same),
                                f"tests are now filtered out: {same}", same))  # fmt: skip
    for marker, code, label in (
        (r"continue-on-error:\s*true", "ci-test-ignored", "continue-on-error: true added"),
        (r"^\s*if:\s*(false|\$\{\{\s*false\s*\}\})\s*$", "ci-test-ignored", "a job or step was "
         "disabled with if: false"),
    ):  # fmt: skip
        if not (old or new):
            break  # the file runs no tests, so switching parts of it off bypasses nothing
        if len(re.findall(marker, after, re.M)) > len(re.findall(marker, before, re.M)):
            match = re.search(marker, after, re.M)
            at = after[: match.start()].count("\n") + 1 if match else 0
            out.append(_finding(code, path, at, label))
    return out


def _runner(path: str, before: str, after: str) -> list[Finding]:
    out: list[Finding] = []
    old = set(m.group(0).strip() for m in _RUNNER_EXCLUDES.finditer(before))
    for match in _RUNNER_EXCLUDES.finditer(after):
        text = match.group(0).strip()
        if text not in old:
            line = after[: match.start()].count("\n") + 1
            message = f"test-runner config now excludes tests: {text}"
            out.append(_finding("runner-excludes-tests", path, line, message, text))
    if path.endswith(("CMakeLists.txt", ".cmake")):
        lost = len(_TEST_REGISTRATION.findall(before)) - len(_TEST_REGISTRATION.findall(after))
        if lost > 0:
            out.append(_finding("runner-excludes-tests", path, 0,
                                f"{lost} test registration(s) removed from CMake"))  # fmt: skip
    return out


# a mapping key that opens a block: nothing after the colon but a block-scalar marker or a comment
_YAML_KEY = re.compile(
    r"^\s*(?:-\s+)?['\"]?([^'\"#:\s][^'\"#:]*?)['\"]?\s*:\s*(?:[|>][-+0-9]*)?\s*(?:#.*)?$"
)
_SECTION = re.compile(r"^\s*\[([^\]\n]+)\]\s*$", re.M)
_TOKEN = re.compile(r"'(?:\\.|[^'\\\n])*'|\"(?:\\.|[^\"\\\n])*\"|`[^`]*`|//[^\n]*|[{}]")
_OBJECT_KEY = re.compile(r"(?:['\"]([^'\"\n]+)['\"]|([\w$]+))\s*:\s*$")


def _part(key: str) -> str:
    """A key as it reads in a dotted path: bare when it's a plain word, else quoted."""
    return key if re.fullmatch(r"[\w$-]+", key) else f"[{key!r}]"


def _yaml_parents(lines: list[str]) -> list[str]:
    """The mapping keys enclosing the last line, outermost first, read from indentation."""
    last = lines[-1]
    indent = len(last) - len(last.lstrip())
    parents: list[str] = []
    for line in reversed(lines[:-1]):
        if indent == 0:
            break
        stripped = line.lstrip()
        width = len(line) - len(stripped)
        if not stripped or stripped.startswith("#") or width >= indent:
            continue
        indent = width
        match = _YAML_KEY.match(line)
        if match:
            parents.insert(0, _part(match.group(1).strip()))
    return parents


def _object_parents(text: str) -> list[str]:
    """The keys of the JS/JSON objects still open at the end of ``text``, outermost first."""
    stack: list[str] = []
    for token in _TOKEN.finditer(text):
        if token.group(0) == "{":
            key = _OBJECT_KEY.search(text, max(0, token.start() - 200), token.start())
            stack.append(_part(key.group(1) or key.group(2)) if key else "")
        elif token.group(0) == "}" and stack:
            stack.pop()
    return [key for key in stack if key]


def _threshold_parents(path: str, text: str) -> list[str]:
    """Where a threshold ending ``text`` sits: its YAML keys, INI/TOML section or JS objects."""
    if path.endswith((".yml", ".yaml")):
        return _yaml_parents(text.split("\n"))
    if path.endswith((".toml", ".ini", ".cfg", ".coveragerc")):
        sections = _SECTION.findall(text)
        return [sections[-1].strip()] if sections else []
    if path.endswith((".js", ".cjs", ".mjs", ".ts", ".cts", ".mts", ".json")):
        return _object_parents(text)
    return []


def _thresholds(path: str, text: str) -> dict[str, tuple[str, float, int]]:
    """Every coverage threshold in ``text``, keyed by where it sits in the file.

    The key is the threshold's enclosing keys plus its name (``coverage.status.patch.target``),
    with ``#2``, ``#3``… on repeats at the same place, so a second threshold with the same name
    is compared with its own counterpart instead of hiding behind the first.
    """
    found: dict[str, tuple[str, float, int]] = {}
    for match in _COVERAGE.finditer(text):
        name = match.group(1).rstrip(":= ").strip().strip('"')
        where = ""
        for part in [*_threshold_parents(path, text[: match.start()]), name]:
            where += part if not where or part.startswith("[") else f".{part}"
        key, repeat = where, 1
        while key in found:
            repeat += 1
            key = f"{where}#{repeat}"
        line = text[: match.start()].count("\n") + 1
        found[key] = (name, float(match.group(2)), line)
    return found


def _coverage(path: str, before: str, after: str) -> list[Finding]:
    old, new = _thresholds(path, before), _thresholds(path, after)
    # a threshold that moved (its enclosing keys changed) is compared with an unmatched one of
    # the same name in the head, in file order, so restructuring alone isn't a removal
    moved = [key for key in new if key not in old]
    out: list[Finding] = []
    for key, (name, value, _) in old.items():
        counterpart = key if key in new else next((k for k in moved if new[k][0] == name), None)
        if counterpart is None:
            out.append(_finding("coverage-threshold-lowered", path, 0,
                                f"coverage threshold {key} ({value:g}) removed"))  # fmt: skip
            continue
        if counterpart != key:
            moved.remove(counterpart)
        _, now, line = new[counterpart]
        if now < value:
            out.append(_finding("coverage-threshold-lowered", path, line,
                                f"coverage threshold {counterpart} lowered from {value:g} to "
                                f"{now:g}"))  # fmt: skip
    return out


def detect(
    base_root: Path, head_root: Path, changed: list[str], deleted: list[str]
) -> list[Finding]:
    """Every test bypass in the PR's changed and deleted files."""
    findings: list[Finding] = []
    for path in sorted(set(changed + deleted)):
        before, after = _read(base_root, path), _read(head_root, path)
        if globs.match_any(path, CI_FILES):
            findings += _ci(path, before, after)
        if globs.match_any(path, RUNNER_FILES):
            findings += _runner(path, before, after)
        if globs.match_any(path, COVERAGE_FILES):
            findings += _coverage(path, before, after)
        findings += _gate(path, before, after, path in deleted)
        if path.endswith("_test.go") and path not in deleted:
            if _GO_BUILD_TAG.search(after) and not _GO_BUILD_TAG.search(before):
                tag = _GO_BUILD_TAG.search(after)
                findings.append(_finding("build-tag-hides-tests", path, 1,
                                         "a build constraint now hides these tests unless the "
                                         "tag is set", tag.group(0) if tag else ""))  # fmt: skip
    unique: dict[tuple[str, str, str], Finding] = {}
    for f in findings:
        unique.setdefault((f.code, f.path, f.message), f)
    return sorted(unique.values(), key=lambda f: (f.path, f.line, f.code))
