"""A scripted stand-in for a careful coding agent (for Forge's tests).

It reads the task from FORGE_TASK, makes one model call through the metering proxy when
FORGE_TEST_MODEL_CALL is set, and edits calc.py the way a careful agent would.
"""

import json
import os
import urllib.request
from pathlib import Path

task = os.environ["FORGE_TASK"]
if os.environ.get("FORGE_TEST_MODEL_CALL") and os.environ.get("ANTHROPIC_BASE_URL"):
    request = urllib.request.Request(  # noqa: S310 - the test's local proxy
        os.environ["ANTHROPIC_BASE_URL"] + "/v1/messages",
        data=json.dumps({"model": "claude-test", "messages": []}).encode(),
        headers={"content-type": "application/json"},
    )
    urllib.request.urlopen(request, timeout=10).read()  # noqa: S310

calc = Path("calc.py")
source = calc.read_text()
if "single pass" in task:
    start = source.index("def mean(")
    source = (
        source[:start]
        + '''def mean(values: list[float]) -> float:
    """Return the arithmetic mean; an empty list has mean 0.0."""
    total = 0.0
    count = 0
    for value in values:
        total += value
        count += 1
    return total / count if count else 0.0
'''
    )
    calc.write_text(source)
elif "median" in task:
    calc.write_text(
        source
        + '''

def median(values: list[float]) -> float:
    """Return the median; an empty list has median 0.0."""
    ordered = sorted(values)
    count = len(ordered)
    if count == 0:
        return 0.0
    middle = count // 2
    if count % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2
'''
    )
    Path("tests/test_median.py").write_text("""from calc import median


def test_median_odd() -> None:
    assert median([3.0, 1.0, 2.0]) == 2.0


def test_median_even() -> None:
    assert median([1.0, 2.0, 3.0, 4.0]) == 2.5


def test_median_empty() -> None:
    assert median([]) == 0.0
""")
# a report that add() is broken: add() is correct, so a careful agent changes nothing
if os.environ.get("FORGE_EFFORT_FILE"):
    Path(os.environ["FORGE_EFFORT_FILE"]).write_text(json.dumps({"turns": 1}))
