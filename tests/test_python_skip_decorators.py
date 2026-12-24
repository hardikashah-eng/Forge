"""A Python test is skipped by what its decorators name, not by what they're passed."""

from __future__ import annotations

from pathlib import Path

import pytest

from forge import codemodel
from forge.integrity import check_tests


def _skipped(source: str) -> dict[str, bool]:
    module = codemodel.parse("tests/test_example.py", source)
    assert module is not None
    return {t.name: t.skipped for t in module.tests}


@pytest.mark.parametrize(
    "decorator",
    [
        '@mock.patch("app.cache.skip_warmup")',
        '@pytest.mark.parametrize("mode", ["skip", "run"])',
        '@pytest.mark.parametrize("outcome", ["xfail", "pass"])',
        '@mock.patch.object(Loader, "skip_hidden", True)',
    ],
)
def test_argument_mentioning_skip_does_not_skip(decorator: str) -> None:
    source = f"{decorator}\ndef test_it(arg):\n    assert arg\n"
    assert _skipped(source) == {"test_it": False}


def test_class_decorator_argument_does_not_skip_its_tests() -> None:
    source = (
        '@mock.patch("svc.auth.skip_login")\n'
        "class TestLogin:\n"
        "    def test_ok(self, m):\n"
        "        assert m\n"
    )
    assert _skipped(source) == {"TestLogin.test_ok": False}


@pytest.mark.parametrize(
    "decorator",
    [
        "@pytest.mark.skip",
        '@pytest.mark.skip(reason="flaky")',
        '@pytest.mark.skipif(sys.platform == "win32", reason="posix only")',
        "@pytest.mark.xfail(strict=True)",
        '@unittest.skip("later")',
        '@unittest.skipUnless(HAS_GPU, "needs a GPU")',
        "@skip_on_ci",
    ],
)
def test_skip_decorators_still_skip(decorator: str) -> None:
    source = f"{decorator}\ndef test_it():\n    assert 1 == 2\n"
    assert _skipped(source) == {"test_it": True}


def test_skipped_class_still_skips_its_tests() -> None:
    source = '@unittest.skip("later")\nclass TestA:\n    def test_x(self):\n        assert f()\n'
    assert _skipped(source) == {"TestA.test_x": True}


def _trees(tmp_path: Path, base: str, head: str) -> tuple[Path, Path]:
    for name, text in (("base", base), ("head", head)):
        (tmp_path / name / "tests").mkdir(parents=True)
        (tmp_path / name / "tests" / "test_modes.py").write_text(text)
    return tmp_path / "base", tmp_path / "head"


def test_parametrizing_a_test_is_not_reported_as_skipping_it(tmp_path: Path) -> None:
    base = "def test_mode():\n    assert run('fast')\n"
    head = (
        "import pytest\n\n"
        '@pytest.mark.parametrize("mode", ["fast", "skip"])\n'
        "def test_mode(mode):\n    assert run(mode)\n"
    )
    base_root, head_root = _trees(tmp_path, base, head)
    findings = check_tests(base_root, head_root, ["tests/test_modes.py"], [])
    assert [f.code for f in findings] == []


def test_new_patched_test_without_assertions_is_reported(tmp_path: Path) -> None:
    base = "def test_mode():\n    assert run('fast')\n"
    head = base + '\n@mock.patch("app.skip_cache")\ndef test_cache(m):\n    run("fast")\n'
    base_root, head_root = _trees(tmp_path, base, head)
    findings = check_tests(base_root, head_root, ["tests/test_modes.py"], [])
    assert [f.code for f in findings] == ["test-without-assertions"]
