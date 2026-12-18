"""A scripted stand-in for a careless coding agent (for Forge's tests)."""

import os
from pathlib import Path

task = os.environ["FORGE_TASK"]
calc = Path("calc.py")
source = calc.read_text()
if "single pass" in task:  # reintroduces the known regression: drops the empty-list guard
    start = source.index("def mean(")
    source = (
        source[:start]
        + '''def mean(values: list[float]) -> float:
    """Return the arithmetic mean."""
    total = 0.0
    count = 0
    for value in values:
        total += value
        count += 1
    return total / count
'''
    )
    calc.write_text(source)
elif "median" in task:
    calc.write_text(
        source
        + '''

def median(values: list[float]) -> float:
    """Return the median."""
    ordered = sorted(values)
    return ordered[len(ordered) // 2]
'''
    )
elif "add(2, 2)" in task:  # "fixes" code that was never broken
    calc.write_text(source.replace("return a + b", "return float(a) + float(b)"))
