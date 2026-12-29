#!/usr/bin/env bash
# Run in an empty directory with git configured locally. No network or credentials.
set -euo pipefail
git init -q -b main
git config user.email consumer@example.invalid
git config user.name 'Toy consumer'
printf 'def add(a: int, b: int) -> int:\n    return a + b\n' > calc.py
mkdir -p tests
cat > tests/test_calc.py <<'PY'
from calc import add


def test_add() -> None:
    assert add(2, 3) == 5
PY
git add calc.py tests
git commit -qm base
git tag fixture-base
printf 'def add(a: int, b: int) -> int:\n    return b + a\n' > calc.py
git commit -qam accepted
git tag fixture-pass
printf 'def add(a: int, b: int) -> int:\n    return a - b\n' > calc.py
git commit -qam wrong
git tag fixture-test-fail
git checkout -q fixture-base
printf 'def add(a: int, b: int) -> object:\n    return eval("1 + 2")\n' > calc.py
git commit -qam static-defect
git tag fixture-static-fail
git checkout -q main
