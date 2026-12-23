"""A failed GitHub call in ``forge post``/``forge approve`` is one line and exit 2, not a traceback.

Exit 2 is the same "couldn't run" code as a missing token, so the gate step still fails: a
GitHub error never becomes a pass.
"""

from __future__ import annotations

import argparse
import os
import sys
import traceback
from collections.abc import Callable
from pathlib import Path
from urllib.error import HTTPError

from forge import github

Step = Callable[[argparse.Namespace], int]
_GITHUB = Path(github.__file__).resolve()


def failed_call(exc: BaseException) -> str | None:
    """The ``forge.github`` function the error came out of, or None if it didn't come from one."""
    for frame in traceback.extract_tb(exc.__traceback__):
        if Path(frame.filename).resolve() == _GITHUB:
            return frame.name
    return None


def describe(exc: BaseException, secrets: tuple[str, ...] = ()) -> str:
    """The HTTP status (and a rate limit) or the reason, with every secret blanked out."""
    if isinstance(exc, HTTPError):
        text = f"HTTP {exc.code} {exc.reason}"
        if exc.code == 429 or (exc.headers and exc.headers.get("X-RateLimit-Remaining") == "0"):
            text += " (rate limited)"
    else:
        text = str(getattr(exc, "reason", None) or exc) or type(exc).__name__
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return " ".join(text.split())


def guard_github_calls(run: Step) -> Step:
    """Turn an error from a GitHub call inside ``run`` into one line on stderr and exit 2."""

    def guarded(args: argparse.Namespace) -> int:
        try:
            return run(args)
        except (OSError, ValueError) as exc:  # urllib's errors are OSErrors
            call = failed_call(exc)
            if call is None:
                raise
            secrets = tuple(os.environ.get(k, "") for k in ("FORGE_GITHUB_TOKEN", "GITHUB_TOKEN"))
            print(f"forge: {args.command}: GitHub call {call} failed: {describe(exc, secrets)}; "
                  "status not changed", file=sys.stderr)  # fmt: skip
            return 2

    guarded.__name__ = run.__name__
    guarded.__doc__ = run.__doc__
    return guarded
