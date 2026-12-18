from forge.findings import Finding, split_new


def _f(line: int, snippet: str = "except:", code: str = "E722") -> Finding:
    return Finding(
        kind="lint", tool="ruff", code=code, path="a.py", line=line, message="m", snippet=snippet
    )


def test_moved_finding_is_not_new() -> None:
    new, existing = split_new([_f(3)], [_f(40)])
    assert new == []
    assert len(existing) == 1


def test_extra_copy_of_same_finding_is_new() -> None:
    new, existing = split_new([_f(3)], [_f(3), _f(9)])
    assert len(new) == 1
    assert len(existing) == 1


def test_different_code_is_new() -> None:
    new, _ = split_new([_f(3)], [_f(3, code="F401")])
    assert [f.code for f in new] == ["F401"]
