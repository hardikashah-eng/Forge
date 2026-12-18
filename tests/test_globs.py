import pytest

from forge.globs import match


@pytest.mark.parametrize(
    ("path", "pattern", "expected"),
    [
        ("a.py", "**/*.py", True),
        ("src/pkg/a.py", "**/*.py", True),
        ("src/pkg/a.py", "src/*.py", False),
        ("src/pkg/a.py", "src/**", True),
        ("src/pkg/a.pyi", "**/*.py", False),
        ("tests/test_a.py", "tests/*", True),
    ],
)
def test_match(path: str, pattern: str, expected: bool) -> None:
    assert match(path, pattern) is expected
